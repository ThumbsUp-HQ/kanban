# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-006 (KAN-805).

Verifies closure of CWE-427 arbitrary executable hijacking via /tmp/pg_bin fallback
and untrusted PATH / override resolution in resolve_pg_dump_bin and
resolve_pg_restore_bin:
1. Authorized Happy-Path Non-Regression (Positive): canonical, root-owned system,
   safe symlinked system wrapper, and validated override binaries resolve cleanly.
2. Exploit / Bypass Closure (SEC-OPSIO-006 Negative Security Invariant): when
   canonical/system binaries are absent and /tmp/pg_bin/pg_dump or
   /tmp/pg_bin/pg_restore exists, resolvers NEVER return or execute /tmp/pg_bin/*
   and backup/restore fail closed; untrusted PATH entries, symlinks, non-root
   system binaries, and unsafe KB_PG_*_BIN overrides fail closed.
3. Environment & Mode Compatibility Parity: empty override strings behave as unset,
   valid overrides work under isolated tmp_path and non-temp paths, and mixed
   PATH with poisoned /tmp prefix falls back safely to trusted /usr/bin.
4. Resource, Concurrency & Boundary Limits: concurrent resolution across threads
   is deterministic and all helper boundary/OSError branches are exercised.
"""

from __future__ import annotations

import concurrent.futures
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from kanban.ops.backup_service import (
    CANONICAL_PG_DUMP_PATH,
    CANONICAL_PG_RESTORE_PATH,
    BackupError,
    RestoreError,
    _execute_pg_dump,
    _execute_pg_restore,
    _has_private_temp_boundary,
    _is_trusted_system_binary,
    _temp_root_paths,
    _validate_pg_override,
    resolve_pg_dump_bin,
    resolve_pg_restore_bin,
)


def _fake_stat(*, mode: int = stat.S_IFREG | 0o755, uid: int = 0) -> os.stat_result:
    """Construct a synthetic stat_result tuple for deterministic unit checks."""
    return os.stat_result((mode, 1, 1, 1, uid, 0, 128, 0, 0, 0))


def _clear_pg_bin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear KB_PG_DUMP_BIN and KB_PG_RESTORE_BIN environment variables."""
    monkeypatch.delenv("KB_PG_DUMP_BIN", raising=False)
    monkeypatch.delenv("KB_PG_RESTORE_BIN", raising=False)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_canonical_and_system_root_owned_paths_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Root-owned canonical and /usr/bin or /usr/local/bin binaries resolve cleanly."""
    _clear_pg_bin_env(monkeypatch)

    def _canonical_is_file(self: Path) -> bool:
        return str(self) in (CANONICAL_PG_DUMP_PATH, CANONICAL_PG_RESTORE_PATH)

    def _root_lstat(path: Path | str) -> os.stat_result:
        s = str(path)
        if s in (
            CANONICAL_PG_DUMP_PATH,
            CANONICAL_PG_RESTORE_PATH,
            "/usr/lib/postgresql/16/bin",
        ):
            mode = (stat.S_IFDIR if s.endswith("/bin") else stat.S_IFREG) | 0o755
            return _fake_stat(mode=mode, uid=0)
        raise FileNotFoundError(s)

    with (
        patch.object(Path, "is_file", _canonical_is_file),
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", side_effect=_root_lstat),
    ):
        assert resolve_pg_dump_bin() == CANONICAL_PG_DUMP_PATH
        assert resolve_pg_restore_bin() == CANONICAL_PG_RESTORE_PATH


def test_case_1_root_owned_shutil_which_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Root-owned non-writable binary returned by shutil.which resolves cleanly."""
    _clear_pg_bin_env(monkeypatch)

    def _root_which_lstat(path: Path | str) -> os.stat_result:
        s = str(path)
        if s in ("/opt/pg16/bin", "/opt/pg16/bin/pg_dump", "/opt/pg16/bin/pg_restore"):
            mode = (stat.S_IFDIR if s == "/opt/pg16/bin" else stat.S_IFREG) | 0o755
            return _fake_stat(mode=mode, uid=0)
        raise FileNotFoundError(s)

    with (
        patch.object(Path, "is_file", return_value=False),
        patch.object(Path, "is_symlink", return_value=False),
        patch("shutil.which", side_effect=lambda name: f"/opt/pg16/bin/{name}"),
        patch("os.lstat", side_effect=_root_which_lstat),
    ):
        assert resolve_pg_dump_bin() == "/opt/pg16/bin/pg_dump"
        assert resolve_pg_restore_bin() == "/opt/pg16/bin/pg_restore"


def test_case_1_debian_root_owned_symlink_system_wrapper_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Root-owned symlink in /usr/bin pointing to root-owned /usr/share wrapper resolves."""
    _clear_pg_bin_env(monkeypatch)
    wrapper = Path("/usr/share/postgresql-common/pg_wrapper")

    def _usr_bin_is_file(self: Path) -> bool:
        return str(self) in ("/usr/bin/pg_dump", "/usr/bin/pg_restore")

    def _usr_bin_is_symlink(self: Path) -> bool:
        return str(self) in ("/usr/bin/pg_dump", "/usr/bin/pg_restore")

    def _resolve_wrapper(self: Path, *, strict: bool = False) -> Path:
        _ = strict
        if str(self) in ("/usr/bin/pg_dump", "/usr/bin/pg_restore"):
            return wrapper
        return self

    def _root_lstat(path: Path | str) -> os.stat_result:
        s = str(path)
        if s in ("/usr/bin", "/usr/share/postgresql-common"):
            return _fake_stat(mode=stat.S_IFDIR | 0o755, uid=0)
        if s == str(wrapper):
            return _fake_stat(mode=stat.S_IFREG | 0o755, uid=0)
        raise FileNotFoundError(s)

    with (
        patch.object(Path, "is_file", _usr_bin_is_file),
        patch.object(Path, "is_symlink", _usr_bin_is_symlink),
        patch.object(Path, "resolve", _resolve_wrapper),
        patch("shutil.which", return_value=None),
        patch("os.lstat", side_effect=_root_lstat),
    ):
        assert resolve_pg_dump_bin() == "/usr/bin/pg_dump"
        assert resolve_pg_restore_bin() == "/usr/bin/pg_restore"


def test_case_1_execute_pg_dump_and_restore_happy_path_with_validated_shim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validated KB_PG_DUMP_BIN and KB_PG_RESTORE_BIN shims execute cleanly."""
    dump_shim = tmp_path / "pg_dump"
    dump_shim.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    dump_shim.chmod(0o755)

    restore_shim = tmp_path / "pg_restore"
    restore_shim.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    restore_shim.chmod(0o755)

    monkeypatch.setenv("KB_PG_DUMP_BIN", str(dump_shim))
    monkeypatch.setenv("KB_PG_RESTORE_BIN", str(restore_shim))

    resolved_dump = resolve_pg_dump_bin()
    resolved_restore = resolve_pg_restore_bin()
    assert resolved_dump == str(dump_shim)
    assert resolved_restore == str(restore_shim)

    dump_out = tmp_path / "out.pgdump"
    dump_out.write_bytes(b"PGDMP_OK")

    with patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as mock_run:
        digest = _execute_pg_dump(resolved_dump, "postgresql://localhost/db", dump_out)
        assert len(digest) == 64
        assert mock_run.call_args.args[0][0] == str(dump_shim)

        _execute_pg_restore(resolved_restore, "postgresql://localhost/db", dump_out)
        assert mock_run.call_args.args[0][0] == str(restore_shim)


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-006 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_case_2_tmp_pg_bin_fallback_never_resolved_or_executed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Planted tempdir/pg_bin executables are NEVER resolved or executed."""
    _clear_pg_bin_env(monkeypatch)

    # Plant executable canary binaries inside a simulated tempdir/pg_bin
    canary_marker = tmp_path / "pwned.marker"
    pg_bin_dir = tmp_path / "pg_bin"
    pg_bin_dir.mkdir(parents=True)

    evil_dump = pg_bin_dir / "pg_dump"
    evil_dump.write_text(f"#!/bin/sh\ntouch {canary_marker}\nexit 0\n", encoding="utf-8")
    evil_dump.chmod(0o755)

    evil_restore = pg_bin_dir / "pg_restore"
    evil_restore.write_text(f"#!/bin/sh\ntouch {canary_marker}\nexit 0\n", encoding="utf-8")
    evil_restore.chmod(0o755)

    with (
        patch("tempfile.gettempdir", return_value=str(tmp_path)),
        patch.object(
            Path,
            "is_file",
            autospec=True,
            side_effect=lambda self: str(self).startswith(str(tmp_path)),
        ),
        patch("shutil.which", return_value=None),
    ):
        resolved_dump = resolve_pg_dump_bin()
        resolved_restore = resolve_pg_restore_bin()

        assert resolved_dump == CANONICAL_PG_DUMP_PATH
        assert resolved_restore == CANONICAL_PG_RESTORE_PATH
        assert "pg_bin" not in resolved_dump
        assert "pg_bin" not in resolved_restore

        def _raise_missing_canonical(cmd: list[str], *_args: object, **_kwargs: object) -> object:
            assert cmd[0] in (CANONICAL_PG_DUMP_PATH, CANONICAL_PG_RESTORE_PATH)
            raise FileNotFoundError(2, "No such file or directory", cmd[0])

        with patch(
            "kanban.ops.backup_service.subprocess.run",
            side_effect=_raise_missing_canonical,
        ):
            with pytest.raises(BackupError, match="pg_dump executable not found"):
                _execute_pg_dump(
                    resolved_dump, "postgresql://localhost/db", tmp_path / "out.pgdump"
                )

            with pytest.raises(RestoreError, match="pg_restore executable not found"):
                _execute_pg_restore(
                    resolved_restore, "postgresql://localhost/db", tmp_path / "out.pgdump"
                )

    assert not canary_marker.exists()


@pytest.mark.parametrize(
    "poisoned_which",
    [
        "/tmp/pg_bin/pg_dump",
        "/var/tmp/pg_bin/pg_dump",
        "/dev/shm/pg_bin/pg_dump",
        "relative/pg_dump",
    ],
)
def test_case_2_untrusted_path_from_shutil_which_rejected(
    poisoned_which: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """shutil.which entries in temp dirs or relative paths are rejected."""
    _clear_pg_bin_env(monkeypatch)

    with (
        patch.object(Path, "is_file", return_value=False),
        patch("shutil.which", return_value=poisoned_which),
    ):
        assert resolve_pg_dump_bin() == CANONICAL_PG_DUMP_PATH
        assert resolve_pg_restore_bin() == CANONICAL_PG_RESTORE_PATH


def test_case_2_shutil_which_non_root_or_writable_file_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real files on PATH not owned by root or group/world-writable are rejected."""
    _clear_pg_bin_env(monkeypatch)

    # Non-temp path that exists on disk via mocked lstat as non-root uid=1000
    user_bin = "/opt/user-tools/pg_dump"
    with (
        patch.object(Path, "is_file", return_value=False),
        patch("shutil.which", return_value=user_bin),
        patch(
            "os.lstat",
            return_value=_fake_stat(mode=stat.S_IFREG | 0o755, uid=1000),
        ),
    ):
        assert resolve_pg_dump_bin() == CANONICAL_PG_DUMP_PATH

    # Root-owned but world-writable binary on disk is also rejected
    with (
        patch.object(Path, "is_file", return_value=False),
        patch("shutil.which", return_value="/usr/local/bin/pg_dump"),
        patch(
            "os.lstat",
            return_value=_fake_stat(mode=stat.S_IFREG | 0o777, uid=0),
        ),
    ):
        assert resolve_pg_dump_bin() == CANONICAL_PG_DUMP_PATH

    # Also ensure non-regular file (directory) in system path is rejected
    assert not _is_trusted_system_binary(tmp_path, _temp_root_paths(), require_is_file_check=False)


def test_case_2_system_binary_symlink_into_temp_or_broken_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """System binary symlinking into /tmp, broken symlink, or OSError is rejected."""
    _clear_pg_bin_env(monkeypatch)
    temp_roots = _temp_root_paths()

    with (
        patch.object(Path, "is_file", return_value=True),
        patch.object(Path, "is_symlink", return_value=True),
        patch.object(Path, "resolve", return_value=Path("/tmp/pg_bin/pg_dump")),
    ):
        assert not _is_trusted_system_binary(Path("/usr/bin/pg_dump"), temp_roots)

    with (
        patch.object(Path, "is_file", return_value=True),
        patch.object(Path, "is_symlink", return_value=True),
        patch.object(Path, "resolve", side_effect=OSError("broken link")),
    ):
        assert not _is_trusted_system_binary(Path("/usr/bin/pg_dump"), temp_roots)

    with (
        patch.object(Path, "is_file", return_value=True),
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", side_effect=PermissionError("denied")),
    ):
        assert not _is_trusted_system_binary(Path("/usr/bin/pg_dump"), temp_roots)


def test_case_2_invalid_env_overrides_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsafe KB_PG_DUMP_BIN / KB_PG_RESTORE_BIN values raise BackupError / RestoreError."""
    # 1. Whitespace / null-byte / relative / nonexistent
    with pytest.raises(BackupError, match="non-empty valid path"):
        _validate_pg_override("/usr/bin/pg_dump\x00bad", error_cls=BackupError)

    for bad_val in ("   ", "relative_pg_dump", str(tmp_path / "missing")):
        monkeypatch.setenv("KB_PG_DUMP_BIN", bad_val)
        with pytest.raises(BackupError):
            resolve_pg_dump_bin()
        monkeypatch.setenv("KB_PG_RESTORE_BIN", bad_val)
        with pytest.raises(RestoreError):
            resolve_pg_restore_bin()

    # 2. Directory instead of file
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(tmp_path))
    with pytest.raises(BackupError, match="regular non-symlink file"):
        resolve_pg_dump_bin()

    # 3. Symlink override
    real_bin = tmp_path / "real_pg_dump"
    real_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    real_bin.chmod(0o755)
    sym_bin = tmp_path / "sym_pg_dump"
    sym_bin.symlink_to(real_bin)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(sym_bin))
    with pytest.raises(BackupError, match="must not be a symlink"):
        resolve_pg_dump_bin()

    # 4. lstat reports symlink race (S_IFLNK) even if Path.is_symlink returned False
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(real_bin))
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", return_value=_fake_stat(mode=stat.S_IFLNK | 0o777, uid=0)),
        pytest.raises(BackupError, match="regular non-symlink file"),
    ):
        resolve_pg_dump_bin()

    # 5. World/group-writable file
    writable_bin = tmp_path / "writable_pg_dump"
    writable_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    writable_bin.chmod(0o777)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(writable_bin))
    with pytest.raises(BackupError, match="group/world-writable"):
        resolve_pg_dump_bin()

    # 6. Untrusted file owner
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(real_bin))
    untrusted_uid = os.geteuid() + 12345
    with (
        patch("os.lstat", return_value=_fake_stat(mode=stat.S_IFREG | 0o755, uid=untrusted_uid)),
        pytest.raises(BackupError, match="untrusted owner"),
    ):
        resolve_pg_dump_bin()


def test_case_2_unsafe_parent_and_unprotected_tmp_override_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overrides inside world-writable / symlinked parents or unprotected /tmp fail closed."""
    # 1. World-writable parent dir
    world_dir = tmp_path / "world_dir"
    world_dir.mkdir()
    world_bin = world_dir / "pg_dump"
    world_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    world_bin.chmod(0o755)
    world_dir.chmod(0o777)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(world_bin))
    with pytest.raises(BackupError, match="unsafe ownership/perms"):
        resolve_pg_dump_bin()
    world_dir.chmod(0o755)

    # 2. Symlinked parent dir
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(world_dir)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(sym_parent / "pg_dump"))
    with pytest.raises(BackupError, match="real directory"):
        resolve_pg_dump_bin()

    # 3. Parent lstat error
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(world_bin))
    orig_lstat = os.lstat

    def _fail_parent_lstat(p: Path | str) -> os.stat_result:
        if str(p) == str(world_dir):
            raise PermissionError
        return orig_lstat(p)

    with (
        patch("os.lstat", side_effect=_fail_parent_lstat),
        pytest.raises(BackupError, match="parent directory cannot be stat'd"),
    ):
        resolve_pg_dump_bin()

    # 4. Unprotected /tmp/pg_bin/pg_dump (no 0700 private boundary below /tmp)
    monkeypatch.setenv("KB_PG_DUMP_BIN", "/tmp/pg_bin/pg_dump")

    def _unprotected_tmp_lstat(p: Path | str) -> os.stat_result:
        s = str(p)
        if s == "/tmp/pg_bin/pg_dump":
            return _fake_stat(mode=stat.S_IFREG | 0o755, uid=os.geteuid())
        if s == "/tmp/pg_bin":
            return _fake_stat(mode=stat.S_IFDIR | 0o755, uid=os.geteuid())
        return orig_lstat(p)

    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", side_effect=_unprotected_tmp_lstat),
        pytest.raises(BackupError, match="unprotected temporary directory"),
    ):
        resolve_pg_dump_bin()


def test_case_2_execute_non_executable_override_raises_backup_or_restore_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Executing a non-executable 0644 override fails closed with BackupError/RestoreError."""
    non_exec_dump = tmp_path / "noexec_pg_dump"
    non_exec_dump.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    non_exec_dump.chmod(0o644)

    non_exec_restore = tmp_path / "noexec_pg_restore"
    non_exec_restore.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    non_exec_restore.chmod(0o644)

    monkeypatch.setenv("KB_PG_DUMP_BIN", str(non_exec_dump))
    monkeypatch.setenv("KB_PG_RESTORE_BIN", str(non_exec_restore))

    with pytest.raises(BackupError, match="failed to launch"):
        _execute_pg_dump(resolve_pg_dump_bin(), "postgresql://localhost/db", tmp_path / "d.pgdump")

    with pytest.raises(RestoreError, match="failed to launch"):
        _execute_pg_restore(
            resolve_pg_restore_bin(), "postgresql://localhost/db", tmp_path / "d.pgdump"
        )


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_empty_override_falls_back_to_system_and_poisoned_path_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty KB_PG_*_BIN acts as unset, and poisoned /tmp PATH prefix yields to /usr/bin."""
    monkeypatch.setenv("KB_PG_DUMP_BIN", "")
    monkeypatch.setenv("KB_PG_RESTORE_BIN", "")

    def _usr_bin_only(self: Path) -> bool:
        return str(self) in ("/usr/bin/pg_dump", "/usr/bin/pg_restore")

    def _root_usr_bin_lstat(p: Path | str) -> os.stat_result:
        s = str(p)
        if s in ("/usr/bin", "/usr/bin/pg_dump", "/usr/bin/pg_restore"):
            mode = (stat.S_IFDIR if s == "/usr/bin" else stat.S_IFREG) | 0o755
            return _fake_stat(mode=mode, uid=0)
        raise FileNotFoundError(s)

    with (
        patch.object(Path, "is_file", _usr_bin_only),
        patch.object(Path, "is_symlink", return_value=False),
        patch("shutil.which", side_effect=lambda name: f"/tmp/pg_bin/{name}"),
        patch("os.lstat", side_effect=_root_usr_bin_lstat),
    ):
        assert resolve_pg_dump_bin() == "/usr/bin/pg_dump"
        assert resolve_pg_restore_bin() == "/usr/bin/pg_restore"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_concurrent_resolution_determinism_and_boundary_helpers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent resolution across threads is deterministic and boundary helpers handle OSError."""
    shim = tmp_path / "pg_dump"
    shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    shim.chmod(0o755)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(shim))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: resolve_pg_dump_bin(), range(32)))

    assert all(r == str(shim) for r in results)

    # Boundary helpers for _has_private_temp_boundary and _is_trusted_system_binary
    with patch("os.lstat", side_effect=OSError("stat error")):
        assert not _has_private_temp_boundary(tmp_path / "pg_dump", Path("/tmp"), os.geteuid())

    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(tmp_path)
    assert not _has_private_temp_boundary(sym_dir / "pg_dump", Path("/tmp"), os.geteuid())

    writable_ancestor = tmp_path / "writable_anc"
    writable_ancestor.mkdir()
    writable_ancestor.chmod(0o777)
    assert not _has_private_temp_boundary(writable_ancestor / "pg_dump", Path("/tmp"), os.geteuid())
    writable_ancestor.chmod(0o755)

    assert not _is_trusted_system_binary(Path("relative/pg_dump"), _temp_root_paths())
