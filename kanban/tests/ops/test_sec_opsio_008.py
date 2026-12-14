# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-008 (KAN-640).

Verifies closure of CWE-59 / CWE-22 / CWE-400 vulnerabilities in backup creation,
tar archiving, tar extraction, and attachment restoration:
1. Authorized Happy-Path Non-Regression (Positive): full create_backup, verify_backup,
   and restore_backup round-trip carries over nested attachments/ and keyring secrets,
   and decrypted inner tar contains zero archive.tar self-inclusion.
2. Exploit / Bypass Closure (SEC-OPSIO-008 Negative Security Invariant):
   - Symlinked file, symlinked subdirectory, symlinked root, FIFO/non-regular file, or
     root-escaping path inside attachments_dir -> _index_attachments / create_backup
     fails closed with BackupError and writes zero secret bytes to archive.
   - Symlinked source/destination/subdir/file or root escape in _restore_attachments /
     restore_backup fails closed with RestoreError (never silently skipping symlinks).
   - Sibling-prefix traversal (../dest_evil/pwn), absolute paths, NUL bytes, '..' segments,
     symlinks, hardlinks, FIFOs, devices, sparse members, negative sizes, truncated or
     oversized/spoofed streams -> _safe_extract_tar / verify_backup / restore_backup
     fails closed with BackupIntegrityError.
3. Environment & Mode Compatibility Parity: kbkp and kbbak (RawKeySource and
   PassphraseKeySource) round-trip parity with STOR-02 and STOR-06 artifacts.
4. Resource, Concurrency & Boundary Limits: exact MAX_BACKUP_TAR_MEMBERS vs +1,
   exact MAX_BACKUP_TAR_EXTRACTED_BYTES vs +1 (header pre-scan and stream copy),
   and concurrent backup/verify/extract determinism.
"""

from __future__ import annotations

import base64
import concurrent.futures
import errno
import hashlib
import io
import json
import os
import stat
import tarfile
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

from kanban.ops import backup_service
from kanban.ops.backup_crypto import (
    BackupIntegrityError,
    KeySource,
    PassphraseKeySource,
    RawKeySource,
    decrypt_stream,
)
from kanban.ops.backup_service import (
    MAX_BACKUP_TAR_EXTRACTED_BYTES,
    MAX_BACKUP_TAR_MEMBERS,
    BackupError,
    BackupManifest,
    RestoreError,
    _assert_path_in_tree,
    _atomic_write_encrypted_tar,
    _build_tar_archive,
    _copy_and_hash_attachment_nofollow,
    _copy_attachment_nofollow,
    _ensure_real_parent_dirs,
    _index_attachments,
    _open_regular_read_nofollow,
    _restore_attachments,
    _safe_extract_tar,
    _validate_no_symlinks_in_tree,
    _verify_extracted_attachments_index,
    create_backup,
    restore_backup,
    verify_backup,
)
from kanban.standalone.export_service import encrypt_backup

if TYPE_CHECKING:
    from collections.abc import Sequence


def _b64url_32(seed: int) -> str:
    """Return deterministic 32-byte unpadded base64url key for tests."""
    return base64.urlsafe_b64encode(bytes([seed]) * 32).decode("ascii").rstrip("=")


def _write_keyring(path: Path, *, seeds: tuple[int, int, int] = (0x11, 0x22, 0x33)) -> None:
    """Write a valid STOR-06 0600 keyring JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "created_at": "2026-12-13T00:00:00Z",
        "MASTER_KEK": _b64url_32(seeds[0]),
        "KB_AUTH_PEPPER": _b64url_32(seeds[1]),
        "SESSION_HMAC_KEY": _b64url_32(seeds[2]),
        "db_roles": {"kanban_app": "app_pw", "kanban_migrator": "mig_pw"},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)


def _patch_pg_io(pg_payload: bytes = b"PGDMP_SYNTHETIC_OK") -> ExitStack:
    """Patch PostgreSQL subprocess and DB inspection calls for hermetic backup/restore tests."""
    stack = ExitStack()

    def _fake_pg_dump(_bin: str, _db: str, out_file: Path) -> str:
        out_file.write_bytes(pg_payload)
        return hashlib.sha256(pg_payload).hexdigest()

    def _fake_run_sync(result: Any) -> Any:  # noqa: ANN401
        return result

    stack.enter_context(
        patch(
            "kanban.ops.backup_service._inspect_db_metadata",
            new=MagicMock(return_value=("PostgreSQL 16.4", "rev_001")),
        )
    )
    stack.enter_context(
        patch(
            "kanban.ops.backup_service._assert_target_db_empty_or_confirmed",
            new=MagicMock(return_value=None),
        )
    )
    stack.enter_context(
        patch(
            "kanban.ops.backup_service._verify_post_restore_invariants",
            new=MagicMock(return_value=(1, 2)),
        )
    )
    stack.enter_context(patch("kanban.ops.backup_service._run_sync", side_effect=_fake_run_sync))
    stack.enter_context(
        patch("kanban.ops.backup_service.resolve_pg_dump_bin", return_value="/usr/bin/pg_dump")
    )
    stack.enter_context(
        patch("kanban.ops.backup_service._execute_pg_dump", side_effect=_fake_pg_dump)
    )
    stack.enter_context(
        patch(
            "kanban.ops.backup_service.resolve_pg_restore_bin",
            return_value="/usr/bin/pg_restore",
        )
    )
    stack.enter_context(patch("kanban.ops.backup_service._execute_pg_restore", return_value=None))
    return stack


def _decrypt_tar_members(archive_path: Path, key_source: KeySource, out_tar: Path) -> list[str]:
    """Decrypt a .kbbak archive and return the list of inner tar member names."""
    with archive_path.open("rb") as in_f, out_tar.open("wb") as out_f:
        decrypt_stream(in_f, out_f, key_source)
    with tarfile.open(out_tar, "r") as tar:
        return [m.name for m in tar.getmembers()]


def _write_crafted_tar(
    tar_path: Path, entries: Sequence[tuple[tarfile.TarInfo, bytes | None]]
) -> None:
    """Write a tar file containing raw TarInfo headers and optional payloads."""
    with tarfile.open(tar_path, "w") as tar:
        for info, data in entries:
            if data is not None:
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)


def _mock_tar_single_member(member: tarfile.TarInfo) -> MagicMock:
    """Return a context-managed mock TarFile yielding one synthetic TarInfo member."""
    fake_tar = MagicMock()
    fake_tar.__enter__ = MagicMock(return_value=fake_tar)
    fake_tar.__exit__ = MagicMock(return_value=False)
    fake_tar.next = MagicMock(side_effect=[member, None])
    return fake_tar


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_happy_path_roundtrip_and_no_tar_self_inclusion(tmp_path: Path) -> None:
    """Full backup/verify/restore succeeds and inner tar never contains archive.tar."""
    src_att = tmp_path / "src_attachments"
    blob_payload = b"attachment-blob-bytes-0123456789"
    blob_hex = hashlib.sha256(blob_payload).hexdigest()
    blob_path = src_att / "sha256" / blob_hex[:2] / blob_hex[2:4] / blob_hex
    blob_path.parent.mkdir(parents=True)
    blob_path.write_bytes(blob_payload)

    icon_path = src_att / "icons" / "workspace.svg"
    icon_path.parent.mkdir(parents=True)
    icon_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="8" height="8"/></svg>'
    icon_path.write_bytes(icon_bytes)

    src_kr = tmp_path / "src_secrets" / "keyring.json"
    _write_keyring(src_kr)

    archive_path = tmp_path / "roundtrip.kbbak"
    key_source = RawKeySource(b"\x44" * 32)

    with _patch_pg_io():
        summary = create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=archive_path,
            key_source=key_source,
            include_secrets=True,
            keyring_path=src_kr,
            attachments_dir=src_att,
        )

    assert summary.manifest.attachments_count == 2
    assert summary.manifest.includes_keyring_secrets is True

    inner_tar = tmp_path / "inspected_inner.tar"
    member_names = _decrypt_tar_members(archive_path, key_source, inner_tar)
    assert "archive.tar" not in member_names
    assert not any(name.endswith("archive.tar") for name in member_names)
    assert "manifest.json" in member_names
    assert "database.pgdump" in member_names
    assert "secrets_carryover.json" in member_names
    assert f"attachments/sha256/{blob_hex[:2]}/{blob_hex[2:4]}/{blob_hex}" in member_names
    assert "attachments/icons/workspace.svg" in member_names

    assert verify_backup(archive_path, key_source).attachments_count == 2

    dst_att = tmp_path / "dst_attachments"
    dst_kr = tmp_path / "dst_secrets" / "keyring.json"
    with _patch_pg_io():
        report = restore_backup(
            archive_path=archive_path,
            target_db_url="postgresql://localhost/kanban_dst",
            key_source=key_source,
            confirm_overwrite=True,
            target_keyring_path=dst_kr,
            restore_attachments_dir=dst_att,
        )

    assert report.secrets_restored is True
    assert report.attachments_restored == 2
    assert (dst_att / "sha256" / blob_hex[:2] / blob_hex[2:4] / blob_hex).read_bytes() == (
        blob_payload
    )
    assert (dst_att / "icons" / "workspace.svg").read_bytes() == icon_bytes
    restored_kr = json.loads(dst_kr.read_text(encoding="utf-8"))
    assert restored_kr["MASTER_KEK"] == _b64url_32(0x11)
    assert restored_kr["KB_AUTH_PEPPER"] == _b64url_32(0x22)


def test_case_1_build_tar_archive_excludes_tar_out_path_inside_work_dir(tmp_path: Path) -> None:
    """Direct _build_tar_archive with tar_out_path inside work_dir never includes itself."""
    direct_dir = tmp_path / "direct_work"
    direct_dir.mkdir()
    (direct_dir / "hello.txt").write_text("hi", encoding="utf-8")
    (direct_dir / "nested").mkdir()
    (direct_dir / "nested" / "sub.txt").write_text("sub", encoding="utf-8")
    direct_tar = direct_dir / "archive.tar"

    _build_tar_archive(direct_dir, direct_tar)
    with tarfile.open(direct_tar, "r") as tar:
        direct_names = [m.name for m in tar.getmembers()]
    assert "archive.tar" not in direct_names
    assert "hello.txt" in direct_names
    assert "nested/sub.txt" in direct_names

    # Also verify nested tar output path inside subdirectory is excluded by filter
    sub_tar = direct_dir / "nested" / "inner.tar"
    _build_tar_archive(direct_dir, sub_tar)
    with tarfile.open(sub_tar, "r") as tar:
        sub_names = [m.name for m in tar.getmembers()]
    assert "nested/inner.tar" not in sub_names


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-008 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_case_2_create_backup_rejects_symlink_file_and_subdir_zero_exfiltration(
    tmp_path: Path,
) -> None:
    """Symlinked file, subdir, or root in attachments_dir fails closed with zero output."""
    secret_file = tmp_path / "host_secret.txt"
    secret_marker = b"TOP_SECRET_HOST_CREDENTIAL_DO_NOT_EXFILTRATE"
    secret_file.write_bytes(secret_marker)

    external_dir = tmp_path / "external_dir"
    external_dir.mkdir()
    (external_dir / "etc_shadow_copy.txt").write_bytes(secret_marker)

    key_source = RawKeySource(b"\x55" * 32)

    att_sym_file = tmp_path / "att_sym_file"
    att_sym_file.mkdir()
    (att_sym_file / "exfil.txt").symlink_to(secret_file)
    out_file_1 = tmp_path / "out_sym_file.kbbak"
    with _patch_pg_io(), pytest.raises(BackupError, match="symlinked attachment"):
        create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=out_file_1,
            key_source=key_source,
            attachments_dir=att_sym_file,
        )
    assert not out_file_1.exists()

    att_sym_dir = tmp_path / "att_sym_dir"
    att_sym_dir.mkdir()
    (att_sym_dir / "sub_escape").symlink_to(external_dir)
    out_file_2 = tmp_path / "out_sym_dir.kbbak"
    with _patch_pg_io(), pytest.raises(BackupError, match="symlinked attachment"):
        create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=out_file_2,
            key_source=key_source,
            attachments_dir=att_sym_dir,
        )
    assert not out_file_2.exists()

    sym_root = tmp_path / "sym_root"
    sym_root.symlink_to(external_dir)
    out_file_3 = tmp_path / "out_sym_root.kbbak"
    with _patch_pg_io(), pytest.raises(BackupError, match="symlinked attachment"):
        create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=out_file_3,
            key_source=key_source,
            attachments_dir=sym_root,
        )
    assert not out_file_3.exists()


def test_case_2_index_attachments_containment_toctou_and_non_regular_guards(
    tmp_path: Path,
) -> None:
    """_index_attachments and tree helpers reject FIFOs, lstat symlinks, and escapes."""
    att_fifo = tmp_path / "att_fifo"
    att_fifo.mkdir()
    os.mkfifo(att_fifo / "pipe.fifo")
    with pytest.raises(BackupError, match="non-regular attachment"):
        _index_attachments(att_fifo, tmp_path / "work_fifo")

    external_dir = tmp_path / "ext_dir"
    external_dir.mkdir()
    att_sym_dir = tmp_path / "att_sym_dir"
    att_sym_dir.mkdir()
    (att_sym_dir / "sub_escape").symlink_to(external_dir)
    with (
        patch("kanban.ops.backup_service._validate_no_symlinks_in_tree", return_value=None),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _index_attachments(att_sym_dir, tmp_path / "work_toctou_dir")

    clean_att = tmp_path / "clean_att"
    (clean_att / "nested").mkdir(parents=True)
    sample = clean_att / "nested" / "ok.bin"
    sample.write_bytes(b"ok")

    fifo_stat = os.stat_result((stat.S_IFIFO | 0o600, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    with (
        patch("os.fstat", return_value=fifo_stat),
        pytest.raises(BackupError, match="non-regular attachment"),
    ):
        _open_regular_read_nofollow(sample, error_cls=BackupError, action="archive")

    with (
        patch("os.fstat", side_effect=OSError(errno.EIO, "io")),
        pytest.raises(OSError, match="io"),
    ):
        _open_regular_read_nofollow(sample, error_cls=BackupError, action="archive")

    # _assert_path_in_tree lstat symlink, OSError, non-dir, non-reg, and escape checks
    clean_root = clean_att.resolve()
    sym_stat = os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", return_value=sym_stat),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _assert_path_in_tree(
            sample,
            clean_root,
            error_cls=BackupError,
            action="archive",
            expect_dir=False,
        )

    with (
        patch("os.lstat", side_effect=OSError(errno.EIO, "lstat fail")),
        pytest.raises(BackupError, match="Failed to inspect attachment path"),
    ):
        _assert_path_in_tree(
            sample,
            clean_root,
            error_cls=BackupError,
            action="archive",
            expect_dir=False,
        )

    with pytest.raises(BackupError, match="non-directory attachment"):
        _assert_path_in_tree(
            sample,
            clean_root,
            error_cls=BackupError,
            action="archive",
            expect_dir=True,
        )

    with pytest.raises(BackupError, match="escapes root"):
        _assert_path_in_tree(
            sample,
            (tmp_path / "other_root").resolve(),
            error_cls=BackupError,
            action="archive",
            expect_dir=False,
        )


def test_case_2_validate_no_symlinks_in_tree_lstat_and_escape_guards(tmp_path: Path) -> None:
    """_validate_no_symlinks_in_tree and _index_attachments reject lstat symlinks and escapes."""
    clean_att = tmp_path / "clean_att"
    (clean_att / "nested").mkdir(parents=True)
    sample = clean_att / "nested" / "ok.bin"
    sample.write_bytes(b"ok")
    sym_stat = os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 0, 0, 0, 0, 0, 0, 0))

    # _validate_no_symlinks_in_tree root-walk lstat symlink, OSError, and escape
    orig_lstat = os.lstat

    def _lstat_fail_sample(p: os.PathLike[str] | str) -> os.stat_result:
        if Path(p) == sample:
            raise OSError(errno.EIO, "lstat fail")
        return orig_lstat(p)

    def _lstat_sym_sample(p: os.PathLike[str] | str) -> os.stat_result:
        if Path(p) == sample:
            return sym_stat
        return orig_lstat(p)

    with (
        patch("os.lstat", side_effect=_lstat_fail_sample),
        pytest.raises(BackupError, match="Failed to inspect attachment path"),
    ):
        _validate_no_symlinks_in_tree(clean_att, error_cls=BackupError, action="archive")

    with (
        patch.object(Path, "is_symlink", side_effect=[False, True]),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _validate_no_symlinks_in_tree(clean_att, error_cls=BackupError, action="archive")

    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.lstat", side_effect=_lstat_sym_sample),
        pytest.raises(BackupError, match="symlinked attachment"),
    ):
        _validate_no_symlinks_in_tree(clean_att, error_cls=BackupError, action="archive")

    orig_resolve = Path.resolve

    def _escape_tree_resolve(self: Path, *, strict: bool = False) -> Path:
        if self != clean_att:
            return Path("/outside/escape")
        return orig_resolve(self, strict=strict)

    with (
        patch.object(Path, "resolve", _escape_tree_resolve),
        pytest.raises(BackupError, match="escapes root"),
    ):
        _validate_no_symlinks_in_tree(clean_att, error_cls=BackupError, action="archive")

    # _index_attachments staging target escape guard
    def _escape_staging_resolve(self: Path, *, strict: bool = False) -> Path:
        if self.name == "ok.bin" and "work_escape" in str(self):
            return Path("/outside/staging/ok.bin")
        return orig_resolve(self, strict=strict)

    with (
        patch.object(Path, "resolve", _escape_staging_resolve),
        pytest.raises(BackupError, match="escapes staging root"),
    ):
        _index_attachments(clean_att, tmp_path / "work_escape")


def test_case_2_restore_attachments_rejects_symlinks_and_containment_escapes(
    tmp_path: Path,
) -> None:
    """_restore_attachments and verification reject staged/dest symlinks and escapes."""
    ext_secret = tmp_path / "outside_target.txt"
    ext_secret.write_bytes(b"original-host-file")
    ext_dir = tmp_path / "outside_dir"
    ext_dir.mkdir()

    stage_1 = tmp_path / "stage_1"
    (stage_1 / "attachments" / "sub").mkdir(parents=True)
    (stage_1 / "attachments" / "sub" / "evil.lnk").symlink_to(ext_secret)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(stage_1, tmp_path / "dst_1")

    stage_2 = tmp_path / "stage_2"
    (stage_2 / "attachments").mkdir(parents=True)
    (stage_2 / "attachments" / "dir_escape").symlink_to(ext_dir)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(stage_2, tmp_path / "dst_2")

    stage_3 = tmp_path / "stage_3"
    stage_3.mkdir()
    (stage_3 / "attachments").symlink_to(ext_dir)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(stage_3, tmp_path / "dst_3")

    stage_4 = tmp_path / "stage_4"
    stage_4.mkdir()
    (stage_4 / "attachments").write_bytes(b"not-a-dir")
    with pytest.raises(RestoreError, match="non-directory attachment"):
        _restore_attachments(stage_4, tmp_path / "dst_4")

    stage_ok = tmp_path / "stage_ok"
    (stage_ok / "attachments" / "sub").mkdir(parents=True)
    good_src = stage_ok / "attachments" / "sub" / "good.txt"
    good_src.write_bytes(b"clean")
    non_dir_dst = tmp_path / "non_dir_dst"
    non_dir_dst.write_bytes(b"file")
    with pytest.raises(RestoreError, match="non-directory attachment"):
        _restore_attachments(stage_ok, non_dir_dst)

    dst_with_sym = tmp_path / "dst_with_sym"
    dst_with_sym.mkdir()
    (dst_with_sym / "pwn.txt").symlink_to(ext_secret)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _restore_attachments(stage_ok, dst_with_sym)
    assert ext_secret.read_bytes() == b"original-host-file"

    stage_fifo = tmp_path / "stage_fifo"
    (stage_fifo / "attachments").mkdir(parents=True)
    os.mkfifo(stage_fifo / "attachments" / "pipe.fifo")
    with pytest.raises(RestoreError, match="non-regular attachment"):
        _restore_attachments(stage_fifo, tmp_path / "dst_fifo")

    # _restore_attachments target escape guard
    orig_resolve = Path.resolve

    def _escape_restore_resolve(self: Path, *, strict: bool = False) -> Path:
        if self.name == "good.txt" and "dst_escape" in str(self):
            return Path("/outside/restore/good.txt")
        return orig_resolve(self, strict=strict)

    with (
        patch.object(Path, "resolve", _escape_restore_resolve),
        pytest.raises(RestoreError, match="escapes destination"),
    ):
        _restore_attachments(stage_ok, tmp_path / "dst_escape")


def test_case_2_verify_extracted_attachments_and_nofollow_target_symlinks(
    tmp_path: Path,
) -> None:
    """_verify_extracted_attachments_index and nofollow helpers reject symlinks."""
    ext_secret = tmp_path / "outside_target.txt"
    ext_secret.write_bytes(b"original-host-file")
    ext_dir = tmp_path / "outside_dir"
    ext_dir.mkdir()

    stage_1 = tmp_path / "stage_1"
    (stage_1 / "attachments" / "sub").mkdir(parents=True)
    (stage_1 / "attachments" / "sub" / "evil.lnk").symlink_to(ext_secret)

    stage_3 = tmp_path / "stage_3"
    stage_3.mkdir()
    (stage_3 / "attachments").symlink_to(ext_dir)

    stage_ok = tmp_path / "stage_ok"
    (stage_ok / "attachments" / "sub").mkdir(parents=True)
    good_src = stage_ok / "attachments" / "sub" / "good.txt"
    good_src.write_bytes(b"clean")

    manifest = BackupManifest(
        format_version=1,
        created_at="2026-12-13T00:00:00Z",
        alembic_revision="rev1",
        pg_server_version="16",
        sha256_pgdump="a" * 64,
        sha256_attachments_index="b" * 64,
        includes_keyring_secrets=False,
        attachments_count=1,
    )
    with pytest.raises(BackupIntegrityError, match="symlinked attachment"):
        _verify_extracted_attachments_index(stage_1, manifest)

    with pytest.raises(BackupIntegrityError, match="symlinked attachment"):
        _verify_extracted_attachments_index(stage_3, manifest)

    sym_target = tmp_path / "sym_target.bin"
    sym_target.symlink_to(ext_secret)
    with pytest.raises(BackupError, match="symlinked staging path"):
        _copy_and_hash_attachment_nofollow(good_src, sym_target)
    with pytest.raises(RestoreError, match="symlinked attachment"):
        _copy_attachment_nofollow(good_src, sym_target)


def test_case_2_safe_extract_tar_rejects_sibling_prefix_and_bad_paths(tmp_path: Path) -> None:
    """Sibling-prefix traversal, NUL bytes, '..', and empty names fail closed."""
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    sibling_evil = tmp_path / "dest_evil"
    key_source = RawKeySource(b"\x66" * 32)

    sibling_tar = tmp_path / "sibling_prefix.tar"
    ti_sib = tarfile.TarInfo(name="../dest_evil/pwn")
    payload = b"pwned"
    ti_sib.size = len(payload)
    _write_crafted_tar(sibling_tar, [(ti_sib, payload)])

    with pytest.raises(BackupIntegrityError, match="Path traversal"):
        _safe_extract_tar(sibling_tar, dest_dir)
    assert not (sibling_evil / "pwn").exists()

    sibling_kbbak = tmp_path / "sibling_prefix.kbbak"
    _atomic_write_encrypted_tar(sibling_tar, sibling_kbbak, key_source)
    with pytest.raises(BackupIntegrityError, match="Path traversal"):
        verify_backup(sibling_kbbak, key_source)
    with _patch_pg_io(), pytest.raises(BackupIntegrityError, match="Path traversal"):
        restore_backup(sibling_kbbak, "postgresql://localhost/dst", key_source)

    for bad_name in ("", "bad\x00name", "sub/../escape", "\\evil", "."):
        ti = tarfile.TarInfo(name=bad_name)
        ti.type = tarfile.REGTYPE
        ti.size = 1
        with (
            patch("tarfile.open", return_value=_mock_tar_single_member(ti)),
            pytest.raises(BackupIntegrityError, match="Path traversal"),
        ):
            _safe_extract_tar(sibling_tar, dest_dir)


def test_case_2_safe_extract_tar_rejects_special_members_and_spoofed_streams(
    tmp_path: Path,
) -> None:
    """Symlinks, hardlinks, FIFOs, devices, sparse, negative size, and spoofed streams fail."""
    dest_dir = tmp_path / "dest_spec"
    dest_dir.mkdir()
    key_source = RawKeySource(b"\x67" * 32)

    sym_ti = tarfile.TarInfo(name="attachments/evil_sym")
    sym_ti.type = tarfile.SYMTYPE
    sym_ti.linkname = "/etc/passwd"

    lnk_ti = tarfile.TarInfo(name="attachments/evil_hardlink")
    lnk_ti.type = tarfile.LNKTYPE
    lnk_ti.linkname = "/etc/passwd"

    fifo_ti = tarfile.TarInfo(name="attachments/evil_fifo")
    fifo_ti.type = tarfile.FIFOTYPE

    chr_ti = tarfile.TarInfo(name="attachments/evil_chr")
    chr_ti.type = tarfile.CHRTYPE

    blk_ti = tarfile.TarInfo(name="attachments/evil_blk")
    blk_ti.type = tarfile.BLKTYPE

    cont_ti = tarfile.TarInfo(name="attachments/evil_cont")
    cont_ti.type = tarfile.CONTTYPE
    cont_ti.size = 0

    for label, special_ti in [
        ("sym", sym_ti),
        ("lnk", lnk_ti),
        ("fifo", fifo_ti),
        ("chr", chr_ti),
        ("blk", blk_ti),
        ("cont", cont_ti),
    ]:
        spec_tar = tmp_path / f"special_{label}.tar"
        _write_crafted_tar(spec_tar, [(special_ti, None)])
        with pytest.raises(BackupIntegrityError, match=r"Forbidden|Unsupported"):
            _safe_extract_tar(spec_tar, dest_dir)

        spec_kbbak = tmp_path / f"special_{label}.kbbak"
        _atomic_write_encrypted_tar(spec_tar, spec_kbbak, key_source)
        with pytest.raises(BackupIntegrityError, match=r"Forbidden|Unsupported"):
            verify_backup(spec_kbbak, key_source)


def test_case_2_safe_extract_tar_rejects_negative_sparse_corrupt_and_spoofed_streams(
    tmp_path: Path,
) -> None:
    """Negative size, sparse members, corrupt tar, and spoofed/truncated streams fail closed."""
    dest_dir = tmp_path / "dest_spoof_base"
    dest_dir.mkdir()
    dummy_tar = tmp_path / "dummy.tar"

    neg_ti = tarfile.TarInfo(name="neg.txt")
    neg_ti.type = tarfile.REGTYPE
    neg_ti.size = -1
    with (
        patch("tarfile.open", return_value=_mock_tar_single_member(neg_ti)),
        pytest.raises(BackupIntegrityError, match="Invalid negative size"),
    ):
        _safe_extract_tar(dummy_tar, dest_dir)

    sparse_ti = tarfile.TarInfo(name="sparse.bin")
    sparse_ti.type = tarfile.REGTYPE
    sparse_ti.size = 10
    sparse_ti.sparse = [(0, 10)]  # type: ignore[assignment]
    with (
        patch("tarfile.open", return_value=_mock_tar_single_member(sparse_ti)),
        pytest.raises(BackupIntegrityError, match="Forbidden sparse"),
    ):
        _safe_extract_tar(dummy_tar, dest_dir)

    corrupt_tar = tmp_path / "corrupt.tar"
    corrupt_tar.write_bytes(b"NOT_A_VALID_TAR_HEADER" * 20)
    with pytest.raises(BackupIntegrityError, match="Corrupt or invalid tar archive"):
        _safe_extract_tar(corrupt_tar, dest_dir)

    normal_tar = tmp_path / "normal.tar"
    n_ti = tarfile.TarInfo(name="spoofed.txt")
    n_ti.size = 4
    _write_crafted_tar(normal_tar, [(n_ti, b"abcd")])
    dest_spoof = tmp_path / "dest_spoof"
    dest_spoof.mkdir()
    with (
        patch.object(tarfile.TarFile, "extractfile", return_value=io.BytesIO(b"abcdefghij")),
        pytest.raises(BackupIntegrityError, match="exceeds declared size"),
    ):
        _safe_extract_tar(normal_tar, dest_spoof)
    assert not (dest_spoof / "spoofed.txt").exists()

    with (
        patch.object(tarfile.TarFile, "extractfile", return_value=io.BytesIO(b"ab")),
        pytest.raises(BackupIntegrityError, match="truncated"),
    ):
        _safe_extract_tar(normal_tar, dest_spoof)
    assert not (dest_spoof / "spoofed.txt").exists()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (kbkp + kbbak)
# ---------------------------------------------------------------------------


def test_case_3_kbkp_and_kbbak_passphrase_and_raw_mode_parity(tmp_path: Path) -> None:
    """Both legacy KBKP and hardened KBBAK1 (raw & passphrase) restore cleanly."""
    att_dir = tmp_path / "att_mode"
    (att_dir / "sha256" / "aa" / "bb").mkdir(parents=True)
    (att_dir / "sha256" / "aa" / "bb" / "blob.bin").write_bytes(b"passphrase-protected-blob")
    (att_dir / "icons").mkdir(parents=True)
    (att_dir / "icons" / "proj.svg").write_bytes(b"<svg/>")

    pass_src = PassphraseKeySource(
        "correct-horse-battery-staple",
        memory_cost=1024,
        time_cost=1,
        parallelism=1,
    )
    kbbak_path = tmp_path / "mode_test.kbbak"
    with _patch_pg_io():
        summary = create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=kbbak_path,
            key_source=pass_src,
            attachments_dir=att_dir,
        )
    assert summary.manifest.attachments_count == 2
    assert verify_backup(kbbak_path, pass_src).attachments_count == 2

    dst_att = tmp_path / "dst_mode_att"
    with _patch_pg_io():
        rep_kbbak = restore_backup(
            archive_path=kbbak_path,
            target_db_url="postgresql://localhost/kanban_dst",
            key_source=pass_src,
            confirm_overwrite=True,
            restore_attachments_dir=dst_att,
        )
    assert rep_kbbak.attachments_restored == 2
    assert (dst_att / "sha256" / "aa" / "bb" / "blob.bin").read_bytes() == (
        b"passphrase-protected-blob"
    )

    kbkp_bytes = encrypt_backup(b"PGDMP_LEGACY_KBKP", passphrase="legacy-kbkp-passphrase")  # noqa: S106
    kbkp_path = tmp_path / "legacy.kbkp"
    kbkp_path.write_bytes(kbkp_bytes)

    with _patch_pg_io():
        rep_kbkp = restore_backup(
            archive_path=kbkp_path,
            target_db_url="postgresql://localhost/kanban_dst",
            key_source=PassphraseKeySource("legacy-kbkp-passphrase"),
            confirm_overwrite=True,
            restore_attachments_dir=tmp_path / "unused_kbkp_att",
        )
    assert rep_kbkp.attachments_restored == 0
    assert rep_kbkp.workspaces_verified == 1


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_tar_member_and_byte_bounds_exact_cap_vs_plus_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact MAX_BACKUP_TAR_MEMBERS and MAX_BACKUP_TAR_EXTRACTED_BYTES pass while +1 fails."""
    assert MAX_BACKUP_TAR_MEMBERS == 100_000
    assert MAX_BACKUP_TAR_EXTRACTED_BYTES == 4 * 1024 * 1024 * 1024

    monkeypatch.setattr(backup_service, "MAX_BACKUP_TAR_MEMBERS", 4)
    monkeypatch.setattr(backup_service, "MAX_BACKUP_TAR_EXTRACTED_BYTES", 1024 * 1024)

    tar_4 = tmp_path / "exact_4.tar"
    entries_4 = []
    for i in range(4):
        ti = tarfile.TarInfo(name=f"f{i}.txt")
        ti.size = 2
        entries_4.append((ti, b"ok"))
    _write_crafted_tar(tar_4, entries_4)

    dest_4 = tmp_path / "dest_4"
    dest_4.mkdir()
    _safe_extract_tar(tar_4, dest_4)
    assert (dest_4 / "f3.txt").read_bytes() == b"ok"

    tar_5 = tmp_path / "over_5.tar"
    entries_5 = []
    for i in range(5):
        ti = tarfile.TarInfo(name=f"f{i}.txt")
        ti.size = 2
        entries_5.append((ti, b"ok"))
    _write_crafted_tar(tar_5, entries_5)

    dest_5 = tmp_path / "dest_5"
    dest_5.mkdir()
    with pytest.raises(BackupIntegrityError, match="maximum member limit"):
        _safe_extract_tar(tar_5, dest_5)
    assert list(dest_5.iterdir()) == []


def test_case_4_tar_byte_bounds_exact_cap_vs_plus_one_header_and_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact MAX_BACKUP_TAR_EXTRACTED_BYTES passes while +1 fails on header and stream."""
    monkeypatch.setattr(backup_service, "MAX_BACKUP_TAR_MEMBERS", 100)
    monkeypatch.setattr(backup_service, "MAX_BACKUP_TAR_EXTRACTED_BYTES", 32)

    tar_32 = tmp_path / "exact_32.tar"
    ti_a = tarfile.TarInfo(name="a.bin")
    ti_a.size = 16
    ti_b = tarfile.TarInfo(name="b.bin")
    ti_b.size = 16
    _write_crafted_tar(tar_32, [(ti_a, b"A" * 16), (ti_b, b"B" * 16)])

    dest_32 = tmp_path / "dest_32"
    dest_32.mkdir()
    _safe_extract_tar(tar_32, dest_32)
    assert len((dest_32 / "a.bin").read_bytes()) == 16
    assert len((dest_32 / "b.bin").read_bytes()) == 16

    tar_33 = tmp_path / "over_33.tar"
    ti_c = tarfile.TarInfo(name="c.bin")
    ti_c.size = 17
    _write_crafted_tar(tar_33, [(ti_a, b"A" * 16), (ti_c, b"C" * 17)])

    dest_33 = tmp_path / "dest_33"
    dest_33.mkdir()
    with pytest.raises(BackupIntegrityError, match="maximum extracted byte limit"):
        _safe_extract_tar(tar_33, dest_33)
    assert list(dest_33.iterdir()) == []

    dest_stream_over = tmp_path / "dest_stream_over"
    dest_stream_over.mkdir()
    ti_single = tarfile.TarInfo(name="big.bin")
    ti_single.size = 32
    tar_single = tmp_path / "single_32.tar"
    _write_crafted_tar(tar_single, [(ti_single, b"Z" * 32)])
    with (
        patch.object(tarfile.TarFile, "extractfile", return_value=io.BytesIO(b"Z" * 33)),
        pytest.raises(BackupIntegrityError, match="extracted stream exceeds maximum byte limit"),
    ):
        _safe_extract_tar(tar_single, dest_stream_over)
    assert not (dest_stream_over / "big.bin").exists()


def test_case_4_concurrent_backup_verify_and_extract_edge_branches(tmp_path: Path) -> None:
    """Concurrent create_backup / verify_backup stay isolated and edge branches fail closed."""
    key_source = RawKeySource(b"\x77" * 32)
    att_root = tmp_path / "conc_att"
    (att_root / "icons").mkdir(parents=True)
    (att_root / "icons" / "badge.svg").write_bytes(b"<svg id='b'/>")

    def _worker(idx: int) -> list[str]:
        out_kbbak = tmp_path / f"worker_{idx}.kbbak"
        create_backup(
            db_url="postgresql://localhost/kanban",
            out_path=out_kbbak,
            key_source=key_source,
            attachments_dir=att_root,
        )
        manifest = verify_backup(out_kbbak, key_source)
        assert manifest.attachments_count == 1
        return _decrypt_tar_members(out_kbbak, key_source, tmp_path / f"worker_{idx}.tar")

    with (
        _patch_pg_io(b"PGDMP_CONCURRENT"),
        concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool,
    ):
        results = list(pool.map(_worker, range(4)))

    for names in results:
        assert "archive.tar" not in names
        assert "attachments/icons/badge.svg" in names


def test_case_4_safe_extract_tar_defensive_dir_and_stream_error_branches(
    tmp_path: Path,
) -> None:
    """Exercise defensive directory, symlink overwrite, filter, and open error branches."""
    dest_dir = tmp_path / "edge_dest"
    dest_dir.mkdir()
    (dest_dir / "existing_link").symlink_to(tmp_path)
    (dest_dir / "existing_file").write_bytes(b"x")
    with pytest.raises(BackupIntegrityError, match="symlinked attachment path"):
        _ensure_real_parent_dirs(
            dest_dir,
            Path("existing_link/file.txt"),
            error_cls=BackupIntegrityError,
            action="extract into",
        )
    with pytest.raises(BackupIntegrityError, match="non-directory attachment path"):
        _ensure_real_parent_dirs(
            dest_dir,
            Path("existing_file/file.txt"),
            error_cls=BackupIntegrityError,
            action="extract into",
        )

    dir_tar = tmp_path / "with_dirs.tar"
    dir_ti = tarfile.TarInfo(name="attachments/nested_dir")
    dir_ti.type = tarfile.DIRTYPE
    root_dot_ti = tarfile.TarInfo(name=".")
    root_dot_ti.type = tarfile.DIRTYPE
    file_ti = tarfile.TarInfo(name="attachments/nested_dir/item.txt")
    file_ti.size = 4
    _write_crafted_tar(dir_tar, [(root_dot_ti, None), (dir_ti, None), (file_ti, b"data")])

    dir_dest = tmp_path / "dir_dest"
    dir_dest.mkdir()
    _safe_extract_tar(dir_tar, dir_dest)
    assert (dir_dest / "attachments" / "nested_dir" / "item.txt").read_bytes() == b"data"

    # Internal symlink at target_path passes containment check, blocked by is_symlink() guard
    sym_extract_tar = tmp_path / "sym_overwrite.tar"
    over_ti = tarfile.TarInfo(name="target_link.txt")
    over_ti.size = 3
    _write_crafted_tar(sym_extract_tar, [(over_ti, b"123")])
    sym_dest = tmp_path / "sym_dest"
    sym_dest.mkdir()
    (sym_dest / "real_inside.txt").write_bytes(b"safe")
    (sym_dest / "target_link.txt").symlink_to(sym_dest / "real_inside.txt")
    with pytest.raises(BackupIntegrityError, match="symlinked path"):
        _safe_extract_tar(sym_extract_tar, sym_dest)

    normal_tar = tmp_path / "normal_edge.tar"
    n_ti = tarfile.TarInfo(name="f.txt")
    n_ti.size = 1
    _write_crafted_tar(normal_tar, [(n_ti, b"x")])
    with (
        patch("tarfile.data_filter", side_effect=tarfile.FilterError("filtered")),
        pytest.raises(BackupIntegrityError, match="rejected by data filter"),
    ):
        _safe_extract_tar(normal_tar, dir_dest)

    with (
        patch.object(tarfile.TarFile, "extractfile", return_value=None),
        pytest.raises(BackupIntegrityError, match="Failed to read regular tar member stream"),
    ):
        _safe_extract_tar(normal_tar, dir_dest)

    with (
        patch("os.open", side_effect=PermissionError("denied")),
        pytest.raises(BackupIntegrityError, match="Failed to extract archive entry"),
    ):
        _safe_extract_tar(normal_tar, dir_dest)
