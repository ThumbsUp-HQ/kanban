# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for unified secret path patterns and packet containment in qa_packet_verifier."""

from __future__ import annotations

import os
import stat
import struct
import zlib
from typing import TYPE_CHECKING

import pytest

from kanban.ops.qa_packet_verifier import (
    CODE_INVALID_ENTRY,
    CODE_SECRET_PATH_DENIED,
    CODE_SYMLINK_ESCAPE,
    SECRET_PATH_PATTERNS,
    QAPacketContainmentError,
    check_no_symlink_segments,
    collect_packet_files,
    inspect_png_bytes,
    is_secret_repo_path,
    read_regular_bytes_bounded,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "secret_path",
    [
        ".env",
        ".env.production",
        ".env_local",
        ".env-prod",
        ".envrc",
        "subdir/.envrc",
        "subdir/.env_secret",
        "subdir/.env-staging",
        ".direnv",
        ".direnv/flake-inputs",
        "nested/.direnv/cache.bin",
        "certs/server.pem",
        "certs/private.key",
        ".ssh/id_rsa",
        ".git/config",
        "secrets.yaml",
        "aws_credentials.json",
    ],
)
def test_secret_path_patterns_match_sensitive_files(secret_path: str) -> None:
    """Verify unified SECRET_PATH_PATTERNS matches env, envrc, direnv, and key paths."""
    assert is_secret_repo_path(secret_path) is True


@pytest.mark.parametrize(
    "safe_path",
    [
        "",
        "kanban/ops/qa_packet_verifier.py",
        "agent/qa_validator/bundle_inspector.py",
        "docs/env-notes.md",
        "environment/config.py",
        "docs/qa/KAN-957/unit-test-results.txt",
    ],
)
def test_secret_path_patterns_allow_safe_files(safe_path: str) -> None:
    """Verify non-secret repository paths are not falsely rejected."""
    assert is_secret_repo_path(safe_path) is False


def test_secret_path_patterns_contains_new_env_entries() -> None:
    """Verify .envrc, .env_*, .env-*, and .direnv/* are present in SECRET_PATH_PATTERNS."""
    for expected in (".envrc", ".env_*", ".env-*", ".direnv", ".direnv/*", "*/.direnv/*"):
        assert expected in SECRET_PATH_PATTERNS


@pytest.mark.parametrize(
    "rel_path",
    [
        ".envrc",
        ".env_local",
        ".env-prod",
        ".direnv/cache",
        "sub/.direnv/item",
    ],
)
def test_collect_packet_files_rejects_secret_files_without_repo_root(
    tmp_path: Path,
    rel_path: str,
) -> None:
    """Verify collect_packet_files enforces secret path denial even without resolved_repo_root."""
    pkt = tmp_path / "packet"
    target = pkt / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("value=1\n", encoding="utf-8")

    with pytest.raises(QAPacketContainmentError) as exc_info:
        collect_packet_files(pkt)
    assert exc_info.value.code == CODE_SECRET_PATH_DENIED


def test_collect_packet_files_rejects_empty_secret_directory(tmp_path: Path) -> None:
    """Verify collect_packet_files refuses even an empty .direnv directory."""
    pkt = tmp_path / "packet"
    (pkt / ".direnv").mkdir(parents=True)

    with pytest.raises(QAPacketContainmentError) as exc_info:
        collect_packet_files(pkt)
    assert exc_info.value.code == CODE_SECRET_PATH_DENIED


def test_check_no_symlink_segments_blocks_parent_symlink(tmp_path: Path) -> None:
    """Verify intermediate parent symlinks raise CODE_SYMLINK_ESCAPE."""
    real_dir = tmp_path / "real"
    leaf_dir = real_dir / "packet"
    leaf_dir.mkdir(parents=True)
    sym_dir = tmp_path / "sym"
    sym_dir.symlink_to(real_dir)

    with pytest.raises(QAPacketContainmentError) as exc_info:
        check_no_symlink_segments(sym_dir / "packet", base_dir=tmp_path, label="packet")
    assert exc_info.value.code == CODE_SYMLINK_ESCAPE


def test_read_regular_bytes_bounded_rejects_symlink_and_non_regular(tmp_path: Path) -> None:
    """Verify O_NOFOLLOW + fstat helper rejects symlinks and FIFOs."""
    real_file = tmp_path / "real.txt"
    real_file.write_text("ok", encoding="utf-8")
    assert read_regular_bytes_bounded(real_file) == b"ok"

    sym = tmp_path / "sym.txt"
    sym.symlink_to(real_file)
    with pytest.raises(QAPacketContainmentError) as sym_exc:
        read_regular_bytes_bounded(sym)
    assert sym_exc.value.code == CODE_SYMLINK_ESCAPE

    fifo = tmp_path / "pipe.fifo"
    os.mkfifo(fifo)
    with pytest.raises(QAPacketContainmentError) as fifo_exc:
        read_regular_bytes_bounded(fifo)
    assert fifo_exc.value.code == CODE_INVALID_ENTRY
    assert stat.S_ISFIFO(os.lstat(fifo).st_mode)


def test_inspect_png_bytes_valid() -> None:
    """Verify inspect_png_bytes extracts exact dimensions from PNG IHDR header."""
    ihdr_data = struct.pack(">IIBBBBB", 64, 32, 8, 2, 0, 0, 0)
    ihdr_crc = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    raw = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + ihdr_crc
    assert inspect_png_bytes(raw, name="sample.png") == (64, 32)
