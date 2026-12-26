# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for KAN-709 / SEC-PERIM-007 (CWE-367).

Verifies atomic O_NOFOLLOW/O_CLOEXEC opening, os.fstat descriptor validation,
bounded single-descriptor reads without path reopening, and parent/ancestor
directory symlink and permission enforcement.
"""

from __future__ import annotations

import base64
import concurrent.futures
import errno
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

from kanban.security.keys import (
    MAX_KEYRING_FILE_BYTES,
    KeyMaterial,
    KeyMaterialError,
    derive_subkey,
    load_key_material,
    validate_keyring_file_permissions,
)


def _b64url(raw: bytes) -> str:
    """Encode raw bytes as an unpadded base64url string."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _make_keyring_json(
    kek: bytes = b"k" * 32,
    pepper: bytes = b"p" * 32,
    hmac_key: bytes = b"h" * 32,
    kid: str = "kek-v1",
) -> str:
    """Build a canonical keyring JSON payload."""
    return json.dumps(
        {
            "MASTER_KEK": _b64url(kek),
            "KB_AUTH_PEPPER": _b64url(pepper),
            "SESSION_HMAC_KEY": _b64url(hmac_key),
            "MASTER_KEK_KID": kid,
        }
    )


def _write_secure_keyring(
    target: Path,
    *,
    mode: int = 0o600,
    content: str | None = None,
) -> Path:
    """Create a strictly permissioned keyring directory and file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.parent.chmod(0o700)
    payload = _make_keyring_json() if content is None else content
    target.write_text(payload, encoding="utf-8")
    target.chmod(mode)
    return target


def _forward_os_open(
    open_fn: Callable[..., int],
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    flags: int,
    mode_arg: int | None,
    dir_fd: int | None,
) -> int:
    """Invoke os.open without supplying a default mode when mode_arg is None."""
    if mode_arg is None:
        return open_fn(path, flags) if dir_fd is None else open_fn(path, flags, dir_fd=dir_fd)
    return (
        open_fn(path, flags, mode_arg)
        if dir_fd is None
        else open_fn(path, flags, mode_arg, dir_fd=dir_fd)
    )


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_sec_perim_007_happy_path_atomic_fd_validation_and_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: int,
) -> None:
    """Valid 0600/0400 keyrings validate and load via O_NOFOLLOW|O_CLOEXEC without path reopen."""
    keyring_file = _write_secure_keyring(tmp_path / "secrets" / f"keyring_{mode:o}.json", mode=mode)
    observed_open_flags: list[int] = []
    real_open = os.open

    def _spy_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode_arg: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        raw_path = os.fspath(path)
        if dir_fd is not None or (isinstance(raw_path, str) and Path(raw_path) == keyring_file):
            observed_open_flags.append(flags)
        return _forward_os_open(real_open, path, flags, mode_arg, dir_fd)

    def _fail_path_stat(*_args: object, **_kwargs: object) -> object:
        msg = "Path.stat must not be called during keyring validation"
        raise AssertionError(msg)

    def _fail_read_text(*_args: object, **_kwargs: object) -> str:
        msg = "Path.read_text must not reopen keyring by path"
        raise AssertionError(msg)

    with (
        patch("os.open", side_effect=_spy_open),
        patch.object(Path, "stat", side_effect=_fail_path_stat),
        patch.object(Path, "read_text", side_effect=_fail_read_text),
    ):
        validate_keyring_file_permissions(keyring_file)
        km = load_key_material(keyring_file=keyring_file)

        monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_file))
        km_env = load_key_material()

    assert isinstance(km, KeyMaterial)
    assert km == km_env
    assert km.master_kek == b"k" * 32
    assert km.auth_pepper == b"p" * 32
    assert km.session_hmac_key == b"h" * 32
    assert repr(km) == "KeyMaterial(<redacted>)"
    assert len(derive_subkey(km.master_kek, "internal-service-v2/mcp-gateway")) == 32

    expected_flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    assert observed_open_flags
    assert all((flags & expected_flags) == expected_flags for flags in observed_open_flags)


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-PERIM-007 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_sec_perim_007_nofollow_blocks_symlink_and_toctou_eloop(tmp_path: Path) -> None:
    """Symlink and dangling symlink keyrings fail at open time via O_NOFOLLOW/ELOOP."""
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    secrets_dir.chmod(0o700)

    real_file = _write_secure_keyring(secrets_dir / "real.json")
    symlink_file = secrets_dir / "sym.json"
    symlink_file.symlink_to(real_file)

    dangling_symlink = secrets_dir / "dangling.json"
    dangling_symlink.symlink_to(secrets_dir / "missing_target.json")

    for target in (symlink_file, dangling_symlink):
        with pytest.raises(KeyMaterialError, match="must not be a symlink"):
            validate_keyring_file_permissions(target)
        with pytest.raises(KeyMaterialError, match="must not be a symlink"):
            load_key_material(keyring_file=target)

    # Simulate TOCTOU swap occurring right at final open(target, O_NOFOLLOW)
    real_open = os.open

    def _eloop_on_file(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode_arg: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if dir_fd is not None and os.fspath(path) == real_file.name:
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")
        return _forward_os_open(real_open, path, flags, mode_arg, dir_fd)

    with (
        patch("os.open", side_effect=_eloop_on_file),
        pytest.raises(KeyMaterialError, match="must not be a symlink"),
    ):
        load_key_material(keyring_file=real_file)


def test_sec_perim_007_fstat_rejects_fifo_and_non_regular_fds(tmp_path: Path) -> None:
    """FIFO, directory, root path, and socket/special fds are rejected non-blockingly via fstat."""
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    secrets_dir.chmod(0o700)

    fifo_path = secrets_dir / "keyring.fifo"
    os.mkfifo(fifo_path)
    fifo_path.chmod(0o600)

    with pytest.raises(KeyMaterialError, match="must be a regular file"):
        validate_keyring_file_permissions(fifo_path)
    with pytest.raises(KeyMaterialError, match="must be a regular file"):
        load_key_material(keyring_file=fifo_path)

    sub_dir = secrets_dir / "subdir"
    sub_dir.mkdir()
    sub_dir.chmod(0o700)
    with pytest.raises(KeyMaterialError, match="must be a regular file"):
        load_key_material(keyring_file=sub_dir)

    with pytest.raises(KeyMaterialError, match="must be a regular file"):
        validate_keyring_file_permissions(Path("/"))

    # Simulate fstat observing a non-regular socket fd even after regular open
    real_file = _write_secure_keyring(secrets_dir / "regular.json")
    real_fstat = os.fstat

    def _socket_fstat(fd: int) -> os.stat_result | SimpleNamespace:
        st = real_fstat(fd)
        if stat.S_ISREG(st.st_mode):
            return SimpleNamespace(
                st_mode=stat.S_IFSOCK | 0o600,
                st_size=st.st_size,
                st_uid=st.st_uid,
            )
        return st

    with (
        patch("os.fstat", side_effect=_socket_fstat),
        pytest.raises(KeyMaterialError, match="must be a regular file"),
    ):
        load_key_material(keyring_file=real_file)


def test_sec_perim_007_rejects_oversized_fd_and_bounded_read_toctou_growth(tmp_path: Path) -> None:
    """Files > 64 KiB fail at fstat AND if appended past 64 KiB before read."""
    secrets_dir = tmp_path / "secrets"
    oversized = _write_secure_keyring(
        secrets_dir / "oversized.json",
        content="x" * (MAX_KEYRING_FILE_BYTES + 1),
    )

    with pytest.raises(KeyMaterialError, match="exceeds maximum allowed size"):
        validate_keyring_file_permissions(oversized)
    with pytest.raises(KeyMaterialError, match="exceeds maximum allowed size"):
        load_key_material(keyring_file=oversized)

    # Simulate TOCTOU append between fstat (small size) and os.read (> 64 KiB)
    valid_file = _write_secure_keyring(secrets_dir / "grow.json")
    real_fstat = os.fstat

    def _small_fstat(fd: int) -> os.stat_result | SimpleNamespace:
        st = real_fstat(fd)
        if stat.S_ISREG(st.st_mode):
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=128,
                st_uid=st.st_uid,
            )
        return st

    with (
        patch("os.fstat", side_effect=_small_fstat),
        patch("os.read", side_effect=[b"a" * (MAX_KEYRING_FILE_BYTES + 1)]),
        pytest.raises(KeyMaterialError, match="exceeds maximum allowed size"),
    ):
        load_key_material(keyring_file=valid_file)


@pytest.mark.parametrize(
    ("bad_mode", "match_text"),
    [
        (0o644, "too permissive"),
        (0o660, "too permissive"),
        (0o604, "too permissive"),
        (0o700, "must not have execute permissions"),
        (0o755, "must not have execute permissions"),
        (0o4600, "too permissive"),
        (0o2600, "too permissive"),
        (0o1600, "too permissive"),
        (0o200, "too permissive"),
    ],
)
def test_sec_perim_007_fstat_rejects_non_0600_0400_modes_and_uid_mismatch(
    tmp_path: Path,
    bad_mode: int,
    match_text: str,
) -> None:
    """Verify fstat rejects insecure modes (setuid/setgid/sticky/0200) and UID mismatch."""
    real_file = _write_secure_keyring(tmp_path / "secrets" / "keyring.json")
    real_fstat = os.fstat

    def _bad_mode_fstat(fd: int) -> os.stat_result | SimpleNamespace:
        st = real_fstat(fd)
        if stat.S_ISREG(st.st_mode):
            return SimpleNamespace(
                st_mode=stat.S_IFREG | bad_mode,
                st_size=st.st_size,
                st_uid=st.st_uid,
            )
        return st

    with (
        patch("os.fstat", side_effect=_bad_mode_fstat),
        pytest.raises(KeyMaterialError, match=match_text),
    ):
        load_key_material(keyring_file=real_file)

    def _foreign_uid_fstat(fd: int) -> os.stat_result | SimpleNamespace:
        st = real_fstat(fd)
        if stat.S_ISREG(st.st_mode):
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=st.st_size,
                st_uid=2000,
            )
        return st

    with (
        patch("os.geteuid", return_value=1000),
        patch("os.fstat", side_effect=_foreign_uid_fstat),
        pytest.raises(KeyMaterialError, match="Keyring file owner mismatch"),
    ):
        load_key_material(keyring_file=real_file)

    with (
        patch("os.geteuid", return_value=0),
        patch("os.fstat", side_effect=_foreign_uid_fstat),
        pytest.raises(KeyMaterialError, match="Root process cannot load keyring file"),
    ):
        load_key_material(keyring_file=real_file)


def test_sec_perim_007_rejects_symlink_and_group_or_world_writable_parents(tmp_path: Path) -> None:
    """Symlinked parents/ancestors and group/world-writable directories are rejected."""
    real_parent = tmp_path / "real_secrets"
    real_parent.mkdir()
    real_parent.chmod(0o700)
    real_keyring = _write_secure_keyring(real_parent / "keyring.json")

    # 1. Immediate parent is a symlink
    sym_parent = tmp_path / "sym_secrets"
    sym_parent.symlink_to(real_parent)
    with pytest.raises(KeyMaterialError, match="must not be a symlink"):
        validate_keyring_file_permissions(sym_parent / "keyring.json")
    with pytest.raises(KeyMaterialError, match="must not be a symlink"):
        load_key_material(keyring_file=sym_parent / "keyring.json")

    # 2. Ancestor directory is a symlink (including traversal with ..)
    nested_real = real_parent / "nested"
    nested_real.mkdir()
    nested_real.chmod(0o700)
    _write_secure_keyring(nested_real / "keyring.json")
    with pytest.raises(KeyMaterialError, match="must not be a symlink"):
        load_key_material(keyring_file=sym_parent / "nested" / "keyring.json")
    with pytest.raises(KeyMaterialError, match="must not be a symlink"):
        load_key_material(keyring_file=sym_parent / ".." / "real_secrets" / "keyring.json")

    # 3. Group-writable immediate parent (0o775 and 0o770) rejected
    for gw_mode in (0o775, 0o770):
        gw_dir = tmp_path / f"gw_{gw_mode:o}"
        gw_dir.mkdir()
        gw_keyring = _write_secure_keyring(gw_dir / "keyring.json")
        gw_dir.chmod(gw_mode)
        with pytest.raises(KeyMaterialError, match="group-writable"):
            validate_keyring_file_permissions(gw_keyring)
        with pytest.raises(KeyMaterialError, match="group-writable"):
            load_key_material(keyring_file=gw_keyring)

    # 4. World-writable immediate parent without sticky bit (0o777) rejected
    ww_dir = tmp_path / "ww_777"
    ww_dir.mkdir()
    ww_keyring = _write_secure_keyring(ww_dir / "keyring.json")
    ww_dir.chmod(0o777)
    with pytest.raises(KeyMaterialError, match="world-writable without sticky bit"):
        load_key_material(keyring_file=ww_keyring)

    # 5. Group-writable ancestor directory rejected even if immediate parent is 0o700
    gw_anc = tmp_path / "gw_anc"
    gw_anc.mkdir()
    child_dir = gw_anc / "secrets"
    child_keyring = _write_secure_keyring(child_dir / "keyring.json")
    gw_anc.chmod(0o770)
    with pytest.raises(KeyMaterialError, match="group-writable"):
        load_key_material(keyring_file=child_keyring)
    gw_anc.chmod(0o700)

    # 6. Non-directory component in parent path and missing parent directory rejected cleanly
    with pytest.raises(KeyMaterialError, match="is not a directory"):
        load_key_material(keyring_file=real_keyring / "child.json")
    with pytest.raises(KeyMaterialError, match="does not exist"):
        load_key_material(keyring_file=tmp_path / "missing_parent" / "keyring.json")


def test_sec_perim_007_bad_utf8_and_os_read_error_fail_closed(tmp_path: Path) -> None:
    """Invalid UTF-8 or OS read errors on fd fail closed with KeyMaterialError."""
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    secrets_dir.chmod(0o700)

    bad_utf8 = secrets_dir / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd\x00")
    bad_utf8.chmod(0o600)
    with pytest.raises(KeyMaterialError, match="Failed to read or parse keyring JSON"):
        load_key_material(keyring_file=bad_utf8)

    valid_kr = _write_secure_keyring(secrets_dir / "read_err.json")
    with (
        patch("os.read", side_effect=OSError(errno.EIO, "I/O error")),
        pytest.raises(KeyMaterialError, match="Failed to read or parse keyring JSON"),
    ):
        load_key_material(keyring_file=valid_kr)


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_sec_perim_007_tmp_path_sticky_parent_relative_and_standalone_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify tmp_path, sticky 0o1777 parent, relative path, and standalone fallback."""
    # 1. Hermetic tmp_path under /tmp (0o1777) passes cleanly
    direct_kr = tmp_path / "direct_keyring.json"
    direct_kr.write_text(_make_keyring_json(), encoding="utf-8")
    direct_kr.chmod(0o600)
    validate_keyring_file_permissions(direct_kr)
    assert load_key_material(keyring_file=direct_kr).master_kek == b"k" * 32

    # 2. Sticky bit parent (0o1777) accepted for parity with /tmp
    sticky_dir = tmp_path / "sticky"
    sticky_dir.mkdir()
    sticky_kr = _write_secure_keyring(sticky_dir / "keyring.json")
    sticky_dir.chmod(0o1777)
    validate_keyring_file_permissions(sticky_kr)
    assert load_key_material(keyring_file=sticky_kr).master_kek == b"k" * 32

    # 3. Relative path traversal resolved safely from cwd
    rel_dir = tmp_path / "rel_secrets"
    _write_secure_keyring(rel_dir / "keyring.json")
    monkeypatch.chdir(tmp_path)
    km_rel = load_key_material(keyring_file=Path("./rel_secrets/keyring.json"))
    assert km_rel.master_kek == b"k" * 32

    # 4. Standalone mode falls back to env when keyring open raises PermissionError
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(direct_kr))
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(b"m" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(b"a" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(b"s" * 32))
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")

    real_open = os.open

    def _eacces_on_file(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode_arg: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if dir_fd is not None and os.fspath(path) == direct_kr.name:
            raise PermissionError(errno.EACCES, "Permission denied")
        return _forward_os_open(real_open, path, flags, mode_arg, dir_fd)

    with patch("os.open", side_effect=_eacces_on_file):
        km_sa = load_key_material()
    assert km_sa.master_kek == b"m" * 32

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    with (
        patch("os.open", side_effect=_eacces_on_file),
        pytest.raises(KeyMaterialError, match="Failed to inspect keyring file"),
    ):
        load_key_material()

    # Standalone with PermissionError on parent directory and missing env fallback re-raises
    def _eacces_on_parent(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode_arg: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if dir_fd is not None and os.fspath(path) == sticky_dir.name:
            raise PermissionError(errno.EACCES, "Permission denied")
        return _forward_os_open(real_open, path, flags, mode_arg, dir_fd)

    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(sticky_kr))
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    with (
        patch("os.open", side_effect=_eacces_on_parent),
        pytest.raises(KeyMaterialError, match="Failed to inspect keyring parent directory"),
    ):
        load_key_material()


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_perim_007_exact_64kib_boundary_and_concurrent_zero_fd_leak(tmp_path: Path) -> None:
    """Exact 65536-byte keyring succeeds, 65537-byte fails, and concurrent loads leak 0 fds."""
    secrets_dir = tmp_path / "secrets"
    base_json = _make_keyring_json()
    pad_len = MAX_KEYRING_FILE_BYTES - len(base_json.encode("utf-8"))
    assert pad_len > 0

    exact_64k = _write_secure_keyring(
        secrets_dir / "exact_64k.json",
        content=base_json + (" " * pad_len),
    )
    assert exact_64k.stat().st_size == MAX_KEYRING_FILE_BYTES
    validate_keyring_file_permissions(exact_64k)
    km_exact = load_key_material(keyring_file=exact_64k)
    assert km_exact.master_kek == b"k" * 32

    over_64k = _write_secure_keyring(
        secrets_dir / "over_64k.json",
        content=base_json + (" " * (pad_len + 1)),
    )
    assert over_64k.stat().st_size == MAX_KEYRING_FILE_BYTES + 1
    with pytest.raises(KeyMaterialError, match="exceeds maximum allowed size"):
        load_key_material(keyring_file=over_64k)

    # Verify zero file descriptor leaks across concurrent loads
    proc_fd = Path("/proc/self/fd")
    before_fds = len(list(proc_fd.iterdir())) if proc_fd.exists() else None

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: load_key_material(keyring_file=exact_64k), range(32)))
    assert len(results) == 32
    assert all(res.master_kek == b"k" * 32 for res in results)

    if before_fds is not None:
        after_fds = len(list(proc_fd.iterdir()))
        assert after_fds <= before_fds


def test_sec_perim_007_key_material_schema_env_and_subkey_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate KeyMaterial bounds, JSON schema errors, env loading, and derive_subkey guards."""
    bad_len = b"x" * 31
    with pytest.raises(KeyMaterialError, match="master_kek must be exactly 32 bytes"):
        KeyMaterial(master_kek=bad_len, auth_pepper=b"p" * 32, session_hmac_key=b"h" * 32)
    with pytest.raises(KeyMaterialError, match="auth_pepper must be exactly 32 bytes"):
        KeyMaterial(master_kek=b"k" * 32, auth_pepper=bad_len, session_hmac_key=b"h" * 32)
    with pytest.raises(KeyMaterialError, match="session_hmac_key must be exactly 32 bytes"):
        KeyMaterial(master_kek=b"k" * 32, auth_pepper=b"p" * 32, session_hmac_key=bad_len)
    with pytest.raises(KeyMaterialError, match="master_kek_kid must be a non-empty string"):
        KeyMaterial(
            master_kek=b"k" * 32,
            auth_pepper=b"p" * 32,
            session_hmac_key=b"h" * 32,
            master_kek_kid="  ",
        )

    secrets_dir = tmp_path / "secrets"
    for name, body, match_re in (
        ("bad_json.json", "{not-json", "Failed to read or parse keyring JSON"),
        ("array.json", "[]", "Keyring JSON root must be an object"),
        ("partial.json", json.dumps({"MASTER_KEK": _b64url(b"k" * 32)}), "Missing required key"),
        (
            "bad_b64.json",
            json.dumps(
                {
                    "MASTER_KEK": "!!!",
                    "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                    "SESSION_HMAC_KEY": _b64url(b"h" * 32),
                }
            ),
            "Failed to decode base64url",
        ),
        (
            "empty_field.json",
            json.dumps(
                {
                    "MASTER_KEK": "",
                    "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                    "SESSION_HMAC_KEY": _b64url(b"h" * 32),
                }
            ),
            "must be a non-empty string",
        ),
        (
            "short_field.json",
            json.dumps(
                {
                    "MASTER_KEK": _b64url(b"k" * 16),
                    "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                    "SESSION_HMAC_KEY": _b64url(b"h" * 32),
                }
            ),
            "must be exactly 32 bytes",
        ),
        (
            "bad_kid.json",
            _make_keyring_json(kid=" "),
            "MASTER_KEK_KID in keyring file",
        ),
    ):
        kr_file = _write_secure_keyring(secrets_dir / name, content=body)
        with pytest.raises(KeyMaterialError, match=match_re):
            load_key_material(keyring_file=kr_file)

    for env_key in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KANBAN_MASTER_KEK_KID",
    ):
        monkeypatch.delenv(env_key, raising=False)

    with pytest.raises(KeyMaterialError, match="No valid key material source found"):
        load_key_material()

    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(b"1" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(b"2" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(b"3" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "   ")
    with pytest.raises(KeyMaterialError, match="KANBAN_MASTER_KEK_KID must be a non-empty string"):
        load_key_material()

    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "env-v1")
    km_env = load_key_material()
    assert km_env.master_kek_kid == "env-v1"

    with pytest.raises(ValueError, match="Invalid subkey purpose"):
        derive_subkey(km_env.master_kek, "Bad Purpose!")
    with pytest.raises(KeyMaterialError, match="length >= 16"):
        derive_subkey(b"short", "session/cookie")
