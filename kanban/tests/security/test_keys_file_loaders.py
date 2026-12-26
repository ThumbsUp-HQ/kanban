# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for KANBAN_*_FILE and /run/secrets fallback key material loading."""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING

import pytest

from kanban.security import keys as keys_mod
from kanban.security.keys import KeyMaterialError, load_key_material

if TYPE_CHECKING:
    from pathlib import Path

_ENV_KEYS = (
    "KANBAN_KEYRING_FILE",
    "KB_KEYRING_PATH",
    "KANBAN_MASTER_KEK",
    "KB_MASTER_KEK_B64",
    "KANBAN_AUTH_PEPPER",
    "KB_AUTH_PEPPER_B64",
    "KANBAN_SESSION_HMAC_KEY",
    "KB_SESSION_HMAC_KEY_B64",
    "KANBAN_MASTER_KEK_KID",
    "KANBAN_MASTER_KEK_FILE",
    "KANBAN_AUTH_PEPPER_FILE",
    "KANBAN_SESSION_HMAC_KEY_FILE",
)
_ORIG_SPECS = keys_mod._SECRET_FILE_SPECS  # noqa: SLF001
_FILE_ENVS = (
    "KANBAN_MASTER_KEK_FILE",
    "KANBAN_AUTH_PEPPER_FILE",
    "KANBAN_SESSION_HMAC_KEY_FILE",
)


def _key() -> tuple[bytes, str]:
    """Key."""
    raw = os.urandom(32)
    return raw, base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Clean env."""
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    # Redirect fallback paths into an empty tmp dir so host /run/secrets never interferes.
    specs = tuple(
        (name, file_env, str(tmp_path / "nodefault" / name), key_env)
        for name, file_env, _default, key_env in _ORIG_SPECS
    )
    monkeypatch.setattr(keys_mod, "_SECRET_FILE_SPECS", specs)


def _write_set(tmp_path: Path, mode: int = 0o600) -> tuple[list[bytes], list[Path]]:
    """Write set."""
    raws: list[bytes] = []
    paths: list[Path] = []
    for idx in range(3):
        raw, text = _key()
        path = tmp_path / f"k{idx}"
        path.write_text(text + "\n")
        path.chmod(mode)
        raws.append(raw)
        paths.append(path)
    return raws, paths


def _point(monkeypatch: pytest.MonkeyPatch, paths: list[Path]) -> None:
    """Point."""
    for env, path in zip(_FILE_ENVS, paths, strict=True):
        monkeypatch.setenv(env, str(path))


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o444, 0o640])
def test_loads_from_file_pointers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int
) -> None:
    """Loads from file pointers."""
    raws, paths = _write_set(tmp_path, mode)
    _point(monkeypatch, paths)
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "kek-v9")
    material = load_key_material()
    assert (material.master_kek, material.auth_pepper, material.session_hmac_key) == tuple(raws)
    assert material.master_kek_kid == "kek-v9"


def test_loads_from_default_secret_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Loads from default secret paths."""
    raws, paths = _write_set(tmp_path)
    specs = tuple(
        (name, file_env, str(path), key_env)
        for (name, file_env, _d, key_env), path in zip(_ORIG_SPECS, paths, strict=True)
    )
    monkeypatch.setattr(keys_mod, "_SECRET_FILE_SPECS", specs)
    assert load_key_material().master_kek == raws[0]


def test_no_files_falls_through_to_error() -> None:
    """No files falls through to error."""
    with pytest.raises(KeyMaterialError, match="No valid key material source found"):
        load_key_material()


def test_env_values_take_precedence_over_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Env values take precedence over files."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, paths)
    env_raw, env_text = _key()
    monkeypatch.setenv("KANBAN_MASTER_KEK", env_text)
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", env_text)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", env_text)
    assert load_key_material().master_kek == env_raw


def test_missing_explicit_pointer_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing explicit pointer fails closed."""
    monkeypatch.setenv("KANBAN_MASTER_KEK_FILE", str(tmp_path / "absent"))
    with pytest.raises(KeyMaterialError, match="KANBAN_MASTER_KEK_FILE does not exist"):
        load_key_material()


def test_partial_set_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Partial set rejected."""
    _raws, paths = _write_set(tmp_path)
    monkeypatch.setenv(_FILE_ENVS[0], str(paths[0]))
    with pytest.raises(KeyMaterialError, match="Incomplete key file set") as exc:
        load_key_material()
    assert "KANBAN_AUTH_PEPPER_FILE" in str(exc.value)


def test_blank_kid_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Blank kid rejected."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, paths)
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "  ")
    with pytest.raises(KeyMaterialError, match="KID"):
        load_key_material()


def test_symlink_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Symlink rejected."""
    _raws, paths = _write_set(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(paths[0])
    _point(monkeypatch, [link, paths[1], paths[2]])
    with pytest.raises(KeyMaterialError, match="symlink"):
        load_key_material()


def test_directory_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Directory rejected."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, [tmp_path, paths[1], paths[2]])
    with pytest.raises(KeyMaterialError, match="regular file"):
        load_key_material()


@pytest.mark.parametrize("mode", [0o666, 0o620, 0o700, 0o610])
def test_unsafe_permissions_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int
) -> None:
    """Unsafe permissions rejected."""
    _raws, paths = _write_set(tmp_path)
    paths[1].chmod(mode)
    _point(monkeypatch, paths)
    with pytest.raises(KeyMaterialError, match="unsafe permissions"):
        load_key_material()


def test_oversize_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Oversize rejected."""
    _raws, paths = _write_set(tmp_path)
    paths[2].write_text("A" * 5000)
    paths[2].chmod(0o600)
    _point(monkeypatch, paths)
    with pytest.raises(KeyMaterialError, match="exceeds 4096"):
        load_key_material()


def test_size_growth_during_read_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Size growth during read rejected."""
    _raws, paths = _write_set(tmp_path)
    paths[0].write_text("A" * 5000)
    paths[0].chmod(0o600)
    real_fstat = os.fstat

    def small_fstat(fd: int) -> os.stat_result:
        st = real_fstat(fd)
        return os.stat_result((st.st_mode, *tuple(st)[1:6], 10, *tuple(st)[7:]))

    monkeypatch.setattr(os, "fstat", small_fstat)
    _point(monkeypatch, paths)
    with pytest.raises(KeyMaterialError, match="exceeds 4096"):
        load_key_material()


def test_read_error_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read error rejected."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, paths)

    def boom(_fd: int, _n: int) -> bytes:
        raise OSError(5, "io")

    monkeypatch.setattr(os, "read", boom)
    with pytest.raises(KeyMaterialError, match="could not be read"):
        load_key_material()


def test_unopenable_file_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unopenable file rejected."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, paths)

    def deny(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(os, "open", deny)
    with pytest.raises(KeyMaterialError, match="cannot be opened"):
        load_key_material()


def test_non_ascii_content_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Non ascii content rejected."""
    _raws, paths = _write_set(tmp_path)
    paths[1].write_bytes(b"\xff\xfe\xfd")
    paths[1].chmod(0o600)
    _point(monkeypatch, paths)
    with pytest.raises(KeyMaterialError, match="ASCII"):
        load_key_material()


@pytest.mark.parametrize(
    "content", ["", "!!!not-base64!!!", base64.urlsafe_b64encode(b"short").decode()]
)
def test_bad_key_errors_never_leak_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    """Bad key errors never leak content."""
    _raws, paths = _write_set(tmp_path)
    paths[0].write_text(content)
    paths[0].chmod(0o600)
    _point(monkeypatch, paths)
    with pytest.raises(KeyMaterialError, match="base64url encoded 32-byte key") as exc:
        load_key_material()
    assert exc.value.__cause__ is None
    if content:
        assert content not in str(exc.value)


def test_foreign_owner_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Foreign owner rejected."""
    _raws, paths = _write_set(tmp_path)
    _point(monkeypatch, paths)

    def reject(_st: os.stat_result) -> None:
        msg = "owner mismatch"
        raise KeyMaterialError(msg)

    monkeypatch.setattr(keys_mod, "_validate_posix_uid", reject)
    with pytest.raises(KeyMaterialError, match="owner mismatch"):
        load_key_material()
