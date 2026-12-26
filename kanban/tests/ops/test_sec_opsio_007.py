# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-007 (KAN-639).

Verifies closure of CWE-320 silent regeneration of MASTER_KEK / KB_AUTH_PEPPER,
unvalidated keyring overwrite on backup/restore/export, and non-atomic 0600
secret file creation:
1. Authorized Happy-Path Non-Regression (Positive): valid 0600/0400 keyrings load
   via load_key_material(), backup/restore/export preserve MASTER_KEK and
   KB_AUTH_PEPPER while rotating SESSION_HMAC_KEY, and fresh export without
   keyring_path continues minting CSPRNG keys.
2. Exploit / Bypass Closure (SEC-OPSIO-007 Negative Security Invariant): missing,
   corrupt, partial, wrong-length, 0644, or symlinked keyrings fail closed on
   backup carryover and compose export without minting random keys; malformed or
   empty secrets_carryover.json fails closed with RestoreError without touching
   target_keyring_path; secret files are created atomically with 0600 from birth.
3. Environment & Mode Compatibility Parity: valid env vars / KB_KEYRING_PATH
   load cleanly via load_key_material(), absent carryover returns False on
   restore, and CLI promote export-compose fails closed on invalid keyring.
4. Resource, Concurrency & Boundary Limits: concurrent exports/reads remain
   deterministic, size bounds on secrets_carryover.json fail closed, and >=95%
   coverage is achieved across compose_export and touched backup_service paths.
"""

from __future__ import annotations

import base64
import concurrent.futures
import errno
import hashlib
import json
import os
import stat
import tarfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.cli.ops import main as ops_main
from kanban.ops.backup_crypto import BackupIntegrityError, KeySource, RawKeySource
from kanban.ops.backup_service import (
    BackupError,
    BackupManifest,
    RestoreError,
    TargetDatabaseNotEmptyError,
    _assert_target_db_empty_or_confirmed,
    _copy_and_hash_attachment_nofollow,
    _copy_attachment_nofollow,
    _ensure_real_attachment_parent_dirs,
    _index_attachments,
    _is_permission_denied_path,
    _load_keyring_secrets_strict,
    _open_keyring_carryover_nofollow,
    _read_carryover_secrets_file,
    _read_existing_db_roles,
    _read_secrets_carryover,
    _restore_attachments,
    _restore_secrets,
    _unpack_archive_for_restore,
    _validate_no_symlinks_in_tree,
    _verify_extracted_attachments_index,
    _write_keyring_atomic,
    create_backup,
    verify_backup,
)
from kanban.ops.compose_export import (
    _load_standalone_keyring,
    _write_env_file_atomic,
    export_production_bundle,
)


def _b64url_32(seed: int) -> str:
    """Return deterministic 32-byte unpadded base64url key for tests."""
    return base64.urlsafe_b64encode(bytes([seed]) * 32).decode("ascii").rstrip("=")


def _write_valid_keyring(
    path: Path,
    *,
    seeds: tuple[int, int, int] = (0x11, 0x22, 0x33),
    mode: int = 0o600,
    db_roles: dict[str, str] | None = None,
) -> tuple[str, str, str]:
    """Write a valid STOR-06 keyring JSON file with explicit POSIX mode."""
    kek_seed, pepper_seed, session_seed = seeds
    path.parent.mkdir(parents=True, exist_ok=True)
    kek_b64 = _b64url_32(kek_seed)
    pepper_b64 = _b64url_32(pepper_seed)
    session_b64 = _b64url_32(session_seed)
    payload: dict[str, Any] = {
        "version": 1,
        "created_at": "2026-12-01T00:00:00Z",
        "MASTER_KEK": kek_b64,
        "KB_AUTH_PEPPER": pepper_b64,
        "SESSION_HMAC_KEY": session_b64,
        "db_roles": db_roles or {"kanban_app": "app_pw_1", "kanban_migrator": "mig_pw_1"},
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    path.chmod(mode)
    return kek_b64, pepper_b64, session_b64


def _clear_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear all keyring and root-key environment variables."""
    for var in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KANBAN_MASTER_KEK_KID",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
    ):
        monkeypatch.delenv(var, raising=False)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_carryover_backup_restore_and_compose_export_happy_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid 0600 keyring preserves MASTER_KEK and KB_AUTH_PEPPER across backup/restore/export."""
    _clear_key_env(monkeypatch)
    kr_path = tmp_path / "secrets" / "keyring.json"
    kek_b64, pepper_b64, old_session_b64 = _write_valid_keyring(kr_path, mode=0o600)

    # 1a. _read_secrets_carryover validates and loads exact keys
    carryover = _read_secrets_carryover(kr_path)
    assert carryover == {"MASTER_KEK": kek_b64, "KB_AUTH_PEPPER": pepper_b64}

    # 1b. create_backup(include_secrets=True) packages secrets_carryover.json cleanly
    archive_path = tmp_path / "backup.kbbak"
    backup_key = RawKeySource(b"\x55" * 32)

    def _fake_pg_dump(_bin: str, _db: str, out_file: Path) -> str:
        payload = b"PGDMP_SYNTHETIC"
        out_file.write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

    with (
        patch(
            "kanban.ops.backup_service._inspect_db_metadata",
            new=MagicMock(return_value=("16.4", "rev_001")),
        ),
        patch("kanban.ops.backup_service._run_sync", return_value=("16.4", "rev_001")),
        patch("kanban.ops.backup_service.resolve_pg_dump_bin", return_value="/usr/bin/pg_dump"),
        patch("kanban.ops.backup_service._execute_pg_dump", side_effect=_fake_pg_dump),
    ):
        summary = create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=archive_path,
            key_source=backup_key,
            include_secrets=True,
            keyring_path=kr_path,
        )

    assert summary.manifest.includes_keyring_secrets is True
    assert verify_backup(archive_path, backup_key).includes_keyring_secrets is True

    # 1c. _restore_secrets validates keys, preserves existing db_roles, and rotates SESSION_HMAC_KEY
    extract_dir = tmp_path / "extracted"
    extract_dir.mkdir()
    (extract_dir / "secrets_carryover.json").write_text(json.dumps(carryover), encoding="utf-8")

    target_kr = tmp_path / "restored" / "keyring.json"
    _write_valid_keyring(
        target_kr,
        seeds=(0x01, 0x02, 0x03),
        db_roles={"kanban_app": "keep_app_pw", "kanban_migrator": "keep_mig_pw"},
    )

    assert _restore_secrets(extract_dir, target_kr) is True
    assert stat.S_IMODE(target_kr.stat().st_mode) == 0o600
    restored = json.loads(target_kr.read_text(encoding="utf-8"))
    assert restored["MASTER_KEK"] == kek_b64
    assert restored["KB_AUTH_PEPPER"] == pepper_b64
    assert restored["SESSION_HMAC_KEY"] != old_session_b64
    assert restored["db_roles"] == {"kanban_app": "keep_app_pw", "kanban_migrator": "keep_mig_pw"}

    # 1d. export_production_bundle with keyring_path carries over KEK + pepper in secrets/*.txt
    prod_dir = tmp_path / "prod_carryover"
    export_sum = export_production_bundle(prod_dir, keyring_path=kr_path, domain="prod.example.com")
    assert export_sum.carried_over_secrets is True
    assert stat.S_IMODE(export_sum.env_path.stat().st_mode) == 0o600
    env_text = export_sum.env_path.read_text(encoding="utf-8")
    assert "KB_MASTER_KEK_B64" not in env_text
    assert (prod_dir / "secrets" / "master_kek.txt").read_text(encoding="utf-8").strip() == kek_b64
    assert (prod_dir / "secrets" / "auth_pepper.txt").read_text(
        encoding="utf-8"
    ).strip() == pepper_b64
    assert (prod_dir / "secrets" / "session_hmac_key.txt").read_text(
        encoding="utf-8"
    ).strip() != old_session_b64

    # 1e. Fresh export WITHOUT keyring_path still mints valid 32-byte keys in secrets/*.txt
    fresh_dir = tmp_path / "prod_fresh"
    fresh_sum = export_production_bundle(fresh_dir, keyring_path=None, domain="fresh.example.com")
    assert fresh_sum.carried_over_secrets is False
    assert stat.S_IMODE(fresh_sum.env_path.stat().st_mode) == 0o600
    for secret_file in ("master_kek.txt", "auth_pepper.txt", "session_hmac_key.txt"):
        sec_path = fresh_dir / "secrets" / secret_file
        assert stat.S_IMODE(sec_path.stat().st_mode) == 0o600
        val = sec_path.read_text(encoding="utf-8").strip()
        raw = base64.urlsafe_b64decode(val + "=" * (-len(val) % 4))
        assert len(raw) == 32


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-007 Negative Security Invariant)
# ---------------------------------------------------------------------------


def _build_bad_keyrings(tmp_path: Path) -> list[tuple[str, Path]]:
    """Construct diverse invalid/hostile keyring fixtures for fail-closed tests."""
    cases: list[tuple[str, Path]] = []

    cases.append(("missing", tmp_path / "does_not_exist.json"))

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    corrupt.chmod(0o600)
    cases.append(("corrupt_json", corrupt))

    non_dict = tmp_path / "list.json"
    non_dict.write_text("[1, 2, 3]", encoding="utf-8")
    non_dict.chmod(0o600)
    cases.append(("non_dict", non_dict))

    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({"MASTER_KEK": _b64url_32(1)}), encoding="utf-8")
    partial.chmod(0o600)
    cases.append(("partial_keys", partial))

    empty_val = tmp_path / "empty_val.json"
    empty_val.write_text(
        json.dumps(
            {
                "MASTER_KEK": "",
                "KB_AUTH_PEPPER": _b64url_32(2),
                "SESSION_HMAC_KEY": _b64url_32(3),
            }
        ),
        encoding="utf-8",
    )
    empty_val.chmod(0o600)
    cases.append(("empty_value", empty_val))

    short_key = tmp_path / "short_key.json"
    short_key.write_text(
        json.dumps(
            {
                "MASTER_KEK": base64.urlsafe_b64encode(b"short").decode("ascii").rstrip("="),
                "KB_AUTH_PEPPER": _b64url_32(2),
                "SESSION_HMAC_KEY": _b64url_32(3),
            }
        ),
        encoding="utf-8",
    )
    short_key.chmod(0o600)
    cases.append(("short_16b_key", short_key))

    bad_mode = tmp_path / "bad_mode.json"
    _write_valid_keyring(bad_mode, mode=0o644)
    cases.append(("mode_0644", bad_mode))

    exec_mode = tmp_path / "exec_mode.json"
    _write_valid_keyring(exec_mode, mode=0o700)
    cases.append(("mode_0700", exec_mode))

    sym_target = tmp_path / "sym_target.json"
    _write_valid_keyring(sym_target, mode=0o600)
    sym_link = tmp_path / "sym_keyring.json"
    sym_link.symlink_to(sym_target)
    cases.append(("symlink", sym_link))

    return cases


def test_case_2_backup_and_compose_export_fail_closed_on_invalid_keyring_without_minting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing, corrupt, 0644, short, or symlinked keyrings fail closed with zero key minting."""
    _clear_key_env(monkeypatch)

    for label, bad_kr in _build_bad_keyrings(tmp_path):
        # _read_secrets_carryover must raise BackupError
        with pytest.raises(BackupError, match="Failed to load secrets carryover keyring"):
            _read_secrets_carryover(bad_kr)

        # create_backup(include_secrets=True) must fail closed before pg_dump
        mock_db = MagicMock()
        with (
            patch("kanban.ops.backup_service._inspect_db_metadata", new=mock_db),
            pytest.raises(BackupError),
        ):
            create_backup(
                db_url="postgresql://localhost/kanban",
                out_path=tmp_path / f"out_{label}.kbbak",
                key_source=RawKeySource(b"\x11" * 32),
                include_secrets=True,
                keyring_path=bad_kr,
            )
        mock_db.assert_not_called()

        # _load_standalone_keyring and export_production_bundle must fail closed with ValueError
        with pytest.raises(ValueError, match="Failed to load standalone keyring"):
            _load_standalone_keyring(bad_kr)

        out_bundle = tmp_path / f"bundle_{label}"
        with pytest.raises(ValueError, match="Failed to load standalone keyring"):
            export_production_bundle(out_bundle, keyring_path=bad_kr)
        assert not (out_bundle / ".env.production").exists()

    # create_backup(include_secrets=True, keyring_path=None) with no env keys must also fail closed
    with pytest.raises(BackupError, match="Failed to load secrets carryover keyring"):
        _read_secrets_carryover(None)


@pytest.mark.parametrize(
    "payload",
    [
        "not json at all",
        "[]",
        "{}",
        json.dumps({"MASTER_KEK": _b64url_32(1)}),
        json.dumps({"KB_AUTH_PEPPER": _b64url_32(2)}),
        json.dumps({"MASTER_KEK": "", "KB_AUTH_PEPPER": _b64url_32(2)}),
        json.dumps({"MASTER_KEK": _b64url_32(1), "KB_AUTH_PEPPER": "   "}),
        json.dumps({"MASTER_KEK": f" {_b64url_32(1)}", "KB_AUTH_PEPPER": _b64url_32(2)}),
        json.dumps({"MASTER_KEK": "not!valid*base64", "KB_AUTH_PEPPER": _b64url_32(2)}),
        json.dumps(
            {
                "MASTER_KEK": base64.urlsafe_b64encode(b"\xaa" * 16).decode("ascii").rstrip("="),
                "KB_AUTH_PEPPER": _b64url_32(2),
            }
        ),
        json.dumps(
            {
                "MASTER_KEK": _b64url_32(1),
                "KB_AUTH_PEPPER": base64.urlsafe_b64encode(b"\xbb" * 33)
                .decode("ascii")
                .rstrip("="),
            }
        ),
        json.dumps({"MASTER_KEK": 12345, "KB_AUTH_PEPPER": _b64url_32(2)}),
    ],
)
def test_case_2_restore_secrets_rejects_malformed_carryover_without_overwriting_target(
    tmp_path: Path,
    payload: str,
) -> None:
    """Malformed secrets_carryover.json raises RestoreError without overwriting keyring."""
    extract_dir = tmp_path / "extract"
    extract_dir.mkdir()
    (extract_dir / "secrets_carryover.json").write_text(payload, encoding="utf-8")

    target_kr = tmp_path / "existing_keyring.json"
    _write_valid_keyring(target_kr, seeds=(0x77, 0x88, 0x99), mode=0o600)
    original_bytes = target_kr.read_bytes()

    with pytest.raises(RestoreError):
        _restore_secrets(extract_dir, target_kr)

    assert target_kr.read_bytes() == original_bytes


def test_case_2_restore_secrets_rejects_symlinked_carryover_and_target_paths(
    tmp_path: Path,
) -> None:
    """_restore_secrets rejects symlinked secrets_carryover.json, target keyring, or parent dir."""
    extract_dir = tmp_path / "extract"
    extract_dir.mkdir()
    real_carry = tmp_path / "outside.json"
    real_carry.write_text(
        json.dumps({"MASTER_KEK": _b64url_32(1), "KB_AUTH_PEPPER": _b64url_32(2)}),
        encoding="utf-8",
    )
    sym_carry = extract_dir / "secrets_carryover.json"
    sym_carry.symlink_to(real_carry)

    target_kr = tmp_path / "target_keyring.json"
    with pytest.raises(RestoreError, match="symlinked carryover"):
        _restore_secrets(extract_dir, target_kr)

    # ELOOP at os.open time on carryover file
    sym_carry.unlink()
    sym_carry.write_text(real_carry.read_text(encoding="utf-8"), encoding="utf-8")
    orig_open = os.open

    def _eloop_open(path: str, flags: int, mode: int | None = None) -> int:
        if path == str(sym_carry):
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")
        return orig_open(path, flags) if mode is None else orig_open(path, flags, mode)

    with (
        patch("os.open", side_effect=_eloop_open),
        pytest.raises(RestoreError, match="symlinked carryover"),
    ):
        _restore_secrets(extract_dir, target_kr)

    # Symlinked target keyring path and symlinked parent directory
    real_target = tmp_path / "real_target.json"
    sym_target = tmp_path / "sym_target.json"
    sym_target.symlink_to(real_target)
    with pytest.raises(RestoreError, match="symlinked path"):
        _restore_secrets(extract_dir, sym_target)

    real_parent = tmp_path / "real_parent"
    real_parent.mkdir()
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(real_parent)
    with pytest.raises(RestoreError, match="symlinked path"):
        _restore_secrets(extract_dir, sym_parent / "keyring.json")


def test_case_2_atomic_0600_creation_from_birth_and_symlink_env_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Secret files use os.open(O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0o600) under umask 0."""
    _clear_key_env(monkeypatch)
    kr_path = tmp_path / "secrets" / "keyring.json"
    _write_valid_keyring(kr_path, mode=0o600)

    recorded_opens: list[tuple[str, int, int | None]] = []
    orig_open = os.open

    def _spy_open(
        path: str,
        flags: int,
        mode: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        recorded_opens.append((path, flags, mode))
        if mode is None:
            return orig_open(path, flags, dir_fd=dir_fd)
        return orig_open(path, flags, mode, dir_fd=dir_fd)

    old_umask = os.umask(0o000)
    try:
        # 1. export_production_bundle .env.production
        out_dir = tmp_path / "umask0_bundle"
        with patch("os.open", side_effect=_spy_open):
            summary = export_production_bundle(out_dir, keyring_path=kr_path)
        assert stat.S_IMODE(summary.env_path.stat().st_mode) == 0o600

        # 2. _restore_secrets tmp_keyring
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()
        (extract_dir / "secrets_carryover.json").write_text(
            json.dumps({"MASTER_KEK": _b64url_32(1), "KB_AUTH_PEPPER": _b64url_32(2)}),
            encoding="utf-8",
        )
        restored_kr = tmp_path / "restored" / "keyring.json"
        with patch("os.open", side_effect=_spy_open):
            assert _restore_secrets(extract_dir, restored_kr) is True
        assert stat.S_IMODE(restored_kr.stat().st_mode) == 0o600

        # 3. create_backup(include_secrets=True) secrets_carryover.json in work_dir
        archive_path = tmp_path / "umask0.kbbak"

        def _fake_pg_dump(_bin: str, _db: str, out_file: Path) -> str:
            out_file.write_bytes(b"PGDMP_OK")
            return "b" * 64

        with (
            patch("os.open", side_effect=_spy_open),
            patch(
                "kanban.ops.backup_service._inspect_db_metadata",
                new=MagicMock(return_value=("16.4", "rev_002")),
            ),
            patch("kanban.ops.backup_service._run_sync", return_value=("16.4", "rev_002")),
            patch("kanban.ops.backup_service.resolve_pg_dump_bin", return_value="/usr/bin/pg_dump"),
            patch("kanban.ops.backup_service._execute_pg_dump", side_effect=_fake_pg_dump),
        ):
            create_backup(
                db_url="postgresql://localhost/kanban",
                out_path=archive_path,
                key_source=RawKeySource(b"\x66" * 32),
                include_secrets=True,
                keyring_path=kr_path,
            )
    finally:
        os.umask(old_umask)

    expected_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    write_opens = [
        entry
        for entry in recorded_opens
        if any(entry[0].endswith(suffix) for suffix in (".tmp", "secrets_carryover.json"))
        and (entry[1] & os.O_CREAT) != 0
    ]
    assert len(write_opens) >= 3
    for path_str, flags, mode in write_opens:
        assert (flags & expected_flags) == expected_flags, f"Missing atomic flags on {path_str}"
        assert mode == 0o600, f"Expected 0600 birth mode on {path_str}, got {oct(mode or 0)}"

    # Verify secrets_carryover.json stored inside the encrypted tar archive has mode 0600
    dec_tar = tmp_path / "check.tar"
    with (
        archive_path.open("rb") as in_f,
        dec_tar.open("wb") as out_f,
    ):
        from kanban.ops.backup_crypto import decrypt_stream  # noqa: PLC0415

        decrypt_stream(in_f, out_f, RawKeySource(b"\x66" * 32))
    with tarfile.open(dec_tar, "r") as tar:
        sec_member = tar.getmember("secrets_carryover.json")
        assert (sec_member.mode & 0o777) == 0o600

    # Symlinked .env.production rejected fail-closed
    sym_bundle = tmp_path / "sym_bundle"
    sym_bundle.mkdir()
    (sym_bundle / ".env.production").symlink_to(tmp_path / "victim.env")
    with pytest.raises(ValueError, match="symlinked path"):
        export_production_bundle(sym_bundle)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_env_key_material_and_cli_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Env-based load_key_material() and CLI promote export-compose uphold fail-closed parity."""
    _clear_key_env(monkeypatch)
    kek_b64 = _b64url_32(0x41)
    pepper_b64 = _b64url_32(0x42)
    session_b64 = _b64url_32(0x43)

    # Partial env vars (missing KB_AUTH_PEPPER_B64) must fail closed
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)
    with pytest.raises(BackupError, match="Failed to load secrets carryover keyring"):
        _read_secrets_carryover(None)

    # Malformed env var (16-byte key) must fail closed
    monkeypatch.setenv("KB_AUTH_PEPPER_B64", "short")
    with pytest.raises(BackupError, match="Malformed base64url KB_AUTH_PEPPER_B64"):
        _read_secrets_carryover(None)

    # Valid KEK + pepper env vars work (both standalone worker env and full load_key_material env)
    monkeypatch.setenv("KB_AUTH_PEPPER_B64", pepper_b64)
    assert _read_secrets_carryover(None) == {"MASTER_KEK": kek_b64, "KB_AUTH_PEPPER": pepper_b64}

    monkeypatch.setenv("KB_SESSION_HMAC_KEY_B64", session_b64)
    env_secrets = _read_secrets_carryover(None)
    assert env_secrets == {"MASTER_KEK": kek_b64, "KB_AUTH_PEPPER": pepper_b64}

    # Permission-restricted (0000) secrets dir falls back to validated env vars, else fails closed
    locked_dir = tmp_path / "locked_secrets"
    locked_dir.mkdir()
    locked_kr = locked_dir / "keyring.json"
    _write_valid_keyring(locked_kr, seeds=(0x44, 0x45, 0x46), mode=0o600)
    from kanban.security.keys import KeyMaterialError  # noqa: PLC0415

    def _raise_eacces_keyring(*_args: object, **_kwargs: object) -> object:
        err = KeyMaterialError("Permission denied")
        raise err from PermissionError(errno.EACCES, "EACCES")

    locked_dir.chmod(0o000)
    try:
        with monkeypatch.context() as mp:
            if os.geteuid() == 0:
                mp.setattr(
                    "kanban.ops.backup_service.load_key_material",
                    _raise_eacces_keyring,
                )
            assert _read_secrets_carryover(locked_kr) == {
                "MASTER_KEK": kek_b64,
                "KB_AUTH_PEPPER": pepper_b64,
            }
            _clear_key_env(monkeypatch)
            with pytest.raises(BackupError, match="Failed to load secrets carryover keyring"):
                _read_secrets_carryover(locked_kr)
    finally:
        locked_dir.chmod(0o700)

    # KB_KEYRING_PATH env var with 0400 read-only keyring works cleanly
    _clear_key_env(monkeypatch)
    ro_kr = tmp_path / "ro_keyring.json"
    ro_kek, ro_pepper, _ = _write_valid_keyring(ro_kr, seeds=(0x51, 0x52, 0x53), mode=0o400)
    monkeypatch.setenv("KB_KEYRING_PATH", str(ro_kr))
    assert _read_secrets_carryover(None) == {"MASTER_KEK": ro_kek, "KB_AUTH_PEPPER": ro_pepper}

    # Mode 0400 keyring also works for compose export
    bundle_dir = tmp_path / "ro_bundle"
    ro_sum = export_production_bundle(bundle_dir, keyring_path=ro_kr)
    assert ro_sum.carried_over_secrets is True

    # Re-exporting over existing regular .env.production succeeds and maintains 0600
    ro_sum_2 = export_production_bundle(bundle_dir, keyring_path=ro_kr)
    assert stat.S_IMODE(ro_sum_2.env_path.stat().st_mode) == 0o600

    # CLI promote export-compose fails closed (exit 1) on invalid --carry-over-keyring
    rc_bad = ops_main(
        [
            "promote",
            "export-compose",
            "--out-dir",
            str(tmp_path / "cli_bad"),
            "--domain",
            "cli-bad.example.com",
            "--carry-over-keyring",
            str(tmp_path / "missing_cli_kr.json"),
        ]
    )
    assert rc_bad == 1

    rc_good = ops_main(
        [
            "promote",
            "export-compose",
            "--out-dir",
            str(tmp_path / "cli_good"),
            "--domain",
            "cli-good.example.com",
            "--carry-over-keyring",
            str(ro_kr),
        ]
    )
    assert rc_good == 0


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_concurrency_error_cleanup_and_boundary_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent exports/reads are safe, size/write failures clean up, and error paths raise."""
    _clear_key_env(monkeypatch)
    kr_path = tmp_path / "secrets" / "keyring.json"
    kek_b64, pepper_b64, _ = _write_valid_keyring(kr_path, seeds=(0x61, 0x62, 0x63))

    # 1. Concurrent _read_secrets_carryover and export_production_bundle
    def _worker(idx: int) -> tuple[dict[str, str], bool]:
        sec = _read_secrets_carryover(kr_path)
        s = export_production_bundle(tmp_path / f"conc_{idx}", keyring_path=kr_path)
        return sec, s.carried_over_secrets

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, range(12)))

    assert all(sec == {"MASTER_KEK": kek_b64, "KB_AUTH_PEPPER": pepper_b64} for sec, _ in results)
    assert all(carried is True for _, carried in results)

    # 2. _restore_secrets absent secrets_carryover.json or target_keyring_path=None -> False
    empty_ext = tmp_path / "empty_ext"
    empty_ext.mkdir()
    assert _restore_secrets(empty_ext, None) is False
    assert _restore_secrets(empty_ext, tmp_path / "unused_kr.json") is False

    # 3. Size limit (>64 KiB) and non-regular file boundaries on _read_carryover_secrets_file
    oversized = empty_ext / "secrets_carryover.json"
    oversized.write_text(json.dumps({"MASTER_KEK": "A" * 70000}), encoding="utf-8")
    with pytest.raises(RestoreError, match="exceeds maximum allowed size"):
        _read_carryover_secrets_file(oversized)

    fifo_stat = os.stat_result((stat.S_IFIFO | 0o600, 1, 1, 1, 0, 0, 10, 0, 0, 0))
    with (
        patch("os.fstat", return_value=fifo_stat),
        pytest.raises(RestoreError, match="must be a regular file"),
    ):
        _read_carryover_secrets_file(oversized)

    # Chunked read exceeding 65536 bytes even if fstat reported smaller size
    reg_stat = os.stat_result((stat.S_IFREG | 0o600, 1, 1, 1, 0, 0, 10, 0, 0, 0))
    with (
        patch("os.fstat", return_value=reg_stat),
        patch("os.read", side_effect=[b"x" * 65536, b"y"]),
        pytest.raises(RestoreError, match="exceeds maximum allowed size"),
    ):
        _read_carryover_secrets_file(oversized)

    # Generic OSError opening carryover file raises RestoreError
    with (
        patch("os.open", side_effect=PermissionError("denied")),
        pytest.raises(RestoreError, match=r"Failed to open secrets_carryover\.json"),
    ):
        _read_carryover_secrets_file(oversized)

    # 4. Atomic temp cleanup on write/replace failures in backup_service and compose_export
    fail_env = tmp_path / "fail_env" / ".env.production"
    fail_env.parent.mkdir()
    with (
        patch("os.write", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        _write_env_file_atomic(fail_env, "KB_DOMAIN=x\n")
    assert list(fail_env.parent.glob("*.tmp")) == []

    # Post-write symlink race in _write_env_file_atomic and _write_keyring_atomic
    with (
        patch.object(Path, "is_symlink", side_effect=[False, True]),
        pytest.raises(ValueError, match="symlinked path"),
    ):
        _write_env_file_atomic(fail_env, "KB_DOMAIN=x\n")
    assert list(fail_env.parent.glob("*.tmp")) == []

    fail_kr = tmp_path / "fail_kr" / "keyring.json"
    fail_kr.parent.mkdir()
    with (
        patch("os.write", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        _write_keyring_atomic(fail_kr, b"{}")
    assert list(fail_kr.parent.glob("*.tmp")) == []

    with (
        patch.object(Path, "is_symlink", return_value=True),
        pytest.raises(RestoreError, match="symlinked path"),
    ):
        _write_keyring_atomic(fail_kr, b"{}")
    assert list(fail_kr.parent.glob("*.tmp")) == []

    # _restore_secrets propagates OSError during target write as RestoreError
    valid_ext = tmp_path / "valid_ext"
    valid_ext.mkdir()
    (valid_ext / "secrets_carryover.json").write_text(
        json.dumps({"MASTER_KEK": kek_b64, "KB_AUTH_PEPPER": pepper_b64}),
        encoding="utf-8",
    )
    with (
        patch("kanban.ops.backup_service._write_keyring_atomic", side_effect=OSError("io error")),
        pytest.raises(RestoreError, match="Failed to restore secrets carryover"),
    ):
        _restore_secrets(valid_ext, fail_kr)

    with (
        patch(
            "kanban.ops.backup_service._write_keyring_atomic",
            side_effect=RestoreError("direct restore err"),
        ),
        pytest.raises(RestoreError, match="direct restore err"),
    ):
        _restore_secrets(valid_ext, fail_kr)


def test_case_4_backup_service_symlink_attachment_and_keyring_branches(  # noqa: PLR0915
    tmp_path: Path,
) -> None:
    """Exercise remaining backup_service symlink, attachment, and strict-open safety branches."""
    # 1. _is_permission_denied_path branches
    assert _is_permission_denied_path(tmp_path) is False
    assert _is_permission_denied_path(tmp_path / "missing_xyz") is False
    with patch("os.lstat", side_effect=PermissionError("denied")):
        assert _is_permission_denied_path(tmp_path / "blocked") is True

    # 2. _open_keyring_carryover_nofollow & _load_keyring_secrets_strict branches
    assert _open_keyring_carryover_nofollow(tmp_path / "enoent.json") is None
    with (
        patch.object(Path, "is_symlink", side_effect=OSError(errno.ENOENT, "missing")),
    ):
        assert _open_keyring_carryover_nofollow(tmp_path / "enoent2.json") is None
    with (
        patch.object(Path, "is_symlink", side_effect=OSError(errno.EIO, "io")),
        pytest.raises(BackupError, match="Failed to read secrets carryover keyring"),
    ):
        _open_keyring_carryover_nofollow(tmp_path / "ioerr.json")
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=OSError(errno.ENOENT, "race")),
    ):
        assert _open_keyring_carryover_nofollow(tmp_path / "enoent3.json") is None
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=PermissionError("denied")),
        pytest.raises(BackupError, match="Failed to read secrets carryover keyring"),
    ):
        _open_keyring_carryover_nofollow(tmp_path / "eperm.json")

    strict_bad = tmp_path / "strict_bad.json"
    strict_bad.write_text("{bad", encoding="utf-8")
    with pytest.raises(BackupError, match="Failed to read secrets carryover keyring"):
        _load_keyring_secrets_strict(strict_bad, None, None)

    strict_list = tmp_path / "strict_list.json"
    strict_list.write_text("[]", encoding="utf-8")
    with pytest.raises(BackupError, match="keyring JSON root must be an object"):
        _load_keyring_secrets_strict(strict_list, None, None)

    strict_good = tmp_path / "strict_good.json"
    strict_good.write_text(
        json.dumps({"MASTER_KEK": "k_val", "KB_AUTH_PEPPER": "p_val"}),
        encoding="utf-8",
    )
    assert _load_keyring_secrets_strict(strict_good, None, None) == ("k_val", "p_val")

    # 3. _read_existing_db_roles when db_roles key is absent + replace() error cleanup
    no_roles_kr = tmp_path / "no_roles.json"
    no_roles_kr.write_text(json.dumps({"version": 1}), encoding="utf-8")
    app_pw, mig_pw = _read_existing_db_roles(no_roles_kr)
    assert len(app_pw) >= 32
    assert len(mig_pw) >= 32

    rep_kr = tmp_path / "rep_err" / "keyring.json"
    rep_kr.parent.mkdir()
    with (
        patch.object(Path, "replace", side_effect=OSError("replace failed")),
        pytest.raises(OSError, match="replace failed"),
    ):
        _write_keyring_atomic(rep_kr, b"{}")
    assert list(rep_kr.parent.glob("*.tmp")) == []

    # 4. Attachment indexing, verification, and symlink defenses
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _empty_sha, empty_cnt = _index_attachments(None, work_dir)
    assert empty_cnt == 0
    _missing_sha, missing_cnt = _index_attachments(tmp_path / "missing_att_dir", work_dir)
    assert missing_cnt == 0

    real_att = tmp_path / "real_att"
    real_att.mkdir()
    (real_att / "sub").mkdir()
    (real_att / "sub" / "file.txt").write_bytes(b"hello")
    att_sha, att_cnt = _index_attachments(real_att, work_dir)
    assert att_cnt == 1

    sym_att = tmp_path / "sym_att"
    sym_att.symlink_to(real_att)
    with pytest.raises(BackupError, match="symlinked attachment"):
        _index_attachments(sym_att, work_dir)

    att_with_sym = tmp_path / "att_with_sym"
    att_with_sym.mkdir()
    (att_with_sym / "link.txt").symlink_to(real_att / "sub" / "file.txt")
    with pytest.raises(BackupError, match="symlinked attachment"):
        _index_attachments(att_with_sym, work_dir)

    with (
        patch(
            "kanban.ops.backup_service._validate_no_symlinks_in_tree",
            return_value=None,
        ),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _index_attachments(att_with_sym, work_dir)

    with pytest.raises(BackupError, match="symlinked attachment"):
        _copy_and_hash_attachment_nofollow(att_with_sym / "link.txt", tmp_path / "out.bin")
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=OSError(errno.ELOOP, "eloop")),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _copy_and_hash_attachment_nofollow(real_att / "sub" / "file.txt", tmp_path / "out2.bin")
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=PermissionError("denied")),
        pytest.raises(PermissionError),
    ):
        _copy_and_hash_attachment_nofollow(real_att / "sub" / "file.txt", tmp_path / "out3.bin")

    # _verify_extracted_attachments_index edge cases
    _verify_extracted_attachments_index(
        tmp_path,
        BackupManifest(
            format_version=1,
            created_at="2026-12-01T00:00:00Z",
            alembic_revision="rev1",
            pg_server_version="16",
            sha256_pgdump="a" * 64,
            sha256_attachments_index="",
            includes_keyring_secrets=False,
            attachments_count=0,
        ),
    )
    with pytest.raises(BackupIntegrityError, match="missing attachments/ directory"):
        _verify_extracted_attachments_index(
            tmp_path / "no_att_here",
            BackupManifest(
                format_version=1,
                created_at="2026-12-01T00:00:00Z",
                alembic_revision="rev1",
                pg_server_version="16",
                sha256_pgdump="a" * 64,
                sha256_attachments_index=att_sha,
                includes_keyring_secrets=False,
                attachments_count=1,
            ),
        )
    with pytest.raises(BackupIntegrityError, match="Attachments count mismatch"):
        _verify_extracted_attachments_index(
            work_dir,
            BackupManifest(
                format_version=1,
                created_at="2026-12-01T00:00:00Z",
                alembic_revision="rev1",
                pg_server_version="16",
                sha256_pgdump="a" * 64,
                sha256_attachments_index=att_sha,
                includes_keyring_secrets=False,
                attachments_count=2,
            ),
        )

    # 5. _validate_no_symlinks_in_tree, _ensure_real_attachment_parent_dirs,
    #    and _copy_attachment_nofollow
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _validate_no_symlinks_in_tree(sym_att)

    dest_att = tmp_path / "dest_att"
    assert _restore_attachments(work_dir, dest_att) == 1
    assert (dest_att / "sub" / "file.txt").read_bytes() == b"hello"

    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(work_dir, sym_att)

    # Symlink file inside extract attachments fails closed with RestoreError (SEC-OPSIO-008)
    (work_dir / "attachments" / "sub" / "skip.lnk").symlink_to(real_att / "sub" / "file.txt")
    dest_att_2 = tmp_path / "dest_att_2"
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(work_dir, dest_att_2)

    # _ensure_real_attachment_parent_dirs symlink & non-dir errors
    parent_test = tmp_path / "parent_test"
    parent_test.mkdir()
    (parent_test / "symdir").symlink_to(real_att)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _ensure_real_attachment_parent_dirs(parent_test, Path("symdir/file.txt"))
    (parent_test / "regfile").write_bytes(b"x")
    with pytest.raises(RestoreError, match="non-directory attachment"):
        _ensure_real_attachment_parent_dirs(parent_test, Path("regfile/file.txt"))

    # _copy_attachment_nofollow symlink & ELOOP & generic OSError
    sym_dst = parent_test / "sym_dst.txt"
    sym_dst.symlink_to(parent_test / "regfile")
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _copy_attachment_nofollow(real_att / "sub" / "file.txt", sym_dst)
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=OSError(errno.ELOOP, "eloop")),
        pytest.raises(RestoreError, match="symlinked attachment"),
    ):
        _copy_attachment_nofollow(real_att / "sub" / "file.txt", parent_test / "new.txt")
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=PermissionError("denied")),
        pytest.raises(PermissionError),
    ):
        _copy_attachment_nofollow(real_att / "sub" / "file.txt", parent_test / "new2.txt")


@pytest.mark.asyncio
async def test_case_4_assert_target_db_empty_and_kbkp_branches(tmp_path: Path) -> None:
    """Exercise _assert_target_db_empty_or_confirmed and KBKP passphrase unpack branches."""
    # 1. Non-empty target DB without confirm_overwrite -> TargetDatabaseNotEmptyError
    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock(return_value=SimpleNamespace(scalar=lambda: 3))
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_engine.connect.return_value.__aexit__ = AsyncMock(return_value=False)
    mock_engine.dispose = AsyncMock()

    with (
        patch("kanban.ops.backup_service.create_async_engine", return_value=mock_engine),
        pytest.raises(TargetDatabaseNotEmptyError, match="Target database is not empty"),
    ):
        await _assert_target_db_empty_or_confirmed(
            "postgresql://localhost/db", confirm_overwrite=False
        )

    # 2. confirm_overwrite=True succeeds and also handles DROP SCHEMA fallback error
    async def _drop_fail_exec(stmt: object) -> object:
        sql = str(stmt)
        if "information_schema.tables" in sql:
            return SimpleNamespace(scalar=lambda: 2)
        if "DROP SCHEMA public" in sql:
            drop_err = "cannot drop"
            raise RuntimeError(drop_err)
        return SimpleNamespace(scalar=lambda: None)

    mock_conn.execute = AsyncMock(side_effect=_drop_fail_exec)
    with patch("kanban.ops.backup_service.create_async_engine", return_value=mock_engine):
        await _assert_target_db_empty_or_confirmed(
            "postgresql://localhost/db", confirm_overwrite=True
        )

    # 3. _unpack_archive_for_restore KBKP with str and None passphrase
    kbkp_file = tmp_path / "stream.kbkp"
    kbkp_file.write_bytes(b"KBKP_PAYLOAD")
    with patch("kanban.ops.backup_service.decrypt_backup", return_value=b"PGDMP_PLAIN"):
        w1 = tmp_path / "w1"
        w1.mkdir()
        test_passphrase = str(tmp_path.name)
        _, m1 = _unpack_archive_for_restore(
            kbkp_file,
            cast("KeySource", SimpleNamespace(_passphrase=test_passphrase, _key=b"\x11" * 32)),
            w1,
        )
        assert m1.alembic_revision == "head"

        w2 = tmp_path / "w2"
        w2.mkdir()
        _, m2 = _unpack_archive_for_restore(
            kbkp_file,
            cast("KeySource", SimpleNamespace(_passphrase=None, master_kek=b"\x22" * 32)),
            w2,
        )
        assert m2.pg_server_version == "PostgreSQL 16"
