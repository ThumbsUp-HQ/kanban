# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Stdlib-only path validation helpers for CI, release, and governance scripts."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "resolve_cli_io_path",
    "resolve_repo_relative_path",
]

_ASCII_SPACE = 32
_ASCII_DEL = 127


def _validate_raw_text(raw: str | Path, *, label: str) -> str:
    text = str(raw)
    if not text.strip():
        msg = f"Empty path supplied for {label}"
        raise ValueError(msg)
    if any(ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in text):
        msg = f"Control character rejected in {label}"
        raise ValueError(msg)
    return text


def _is_within_root(real_target: str, real_root: str) -> bool:
    if real_target == real_root:
        return True
    prefix = real_root if real_root == os.sep else real_root + os.sep
    return real_target.startswith(prefix)


def resolve_repo_relative_path(
    base_dir: Path,
    rel_path: str | Path,
    *,
    label: str = "path",
    reject_symlinks: bool = True,
    allow_base: bool = False,
) -> Path:
    """Resolve a path relative to base_dir and guarantee strict containment."""
    text = _validate_raw_text(rel_path, label=label)
    rel_obj = Path(text)
    if rel_obj.is_absolute() or ".." in rel_obj.parts:
        msg = f"{label} must be a relative path within {base_dir}: {rel_path}"
        raise ValueError(msg)

    candidate = base_dir / rel_obj
    if reject_symlinks and candidate.is_symlink():
        msg = f"Symlink refused for {label}: {rel_path}"
        raise ValueError(msg)

    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(candidate)
    if not _is_within_root(real_target, real_base):
        msg = f"{label} escapes base directory {base_dir}: {rel_path}"
        raise ValueError(msg)
    if not allow_base and real_target == real_base:
        msg = f"{label} cannot equal base directory {base_dir}: {rel_path}"
        raise ValueError(msg)

    return Path(real_target)


def resolve_cli_io_path(
    raw: str | Path,
    *,
    label: str = "path",
    allowed_roots: Sequence[Path] | None = None,
    reject_symlinks: bool = False,
) -> Path:
    """Validate and canonicalize an operator-supplied CLI input/output path."""
    text = _validate_raw_text(raw, label=label)
    raw_obj = Path(text)
    if reject_symlinks and raw_obj.is_symlink():
        msg = f"Symlink refused for {label}: {raw}"
        raise ValueError(msg)

    real_target = os.path.realpath(raw_obj)
    if allowed_roots is not None:
        real_roots = [os.path.realpath(root) for root in allowed_roots]
        if not any(_is_within_root(real_target, real_root) for real_root in real_roots):
            msg = f"{label} is outside allowed roots: {raw}"
            raise ValueError(msg)
    elif not raw_obj.is_absolute() and ".." in raw_obj.parts:
        msg = f"Relative traversal segment '..' rejected for {label}: {raw}"
        raise ValueError(msg)

    return Path(real_target)
