# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Canonical CLI and filesystem path-containment validation helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def check_raw_path_text(raw_path: str, *, label: str = "path") -> None:
    """Reject empty paths and ASCII control characters before path resolution."""
    if not raw_path.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):  # noqa: PLR2004
        msg = f"Invalid {label}: {raw_path!r}"
        raise ValueError(msg)


def _reject_symlink_segments(candidate: Path, *, real_root: str, label: str) -> None:
    """Reject symlinks at candidate or any ancestor strictly beneath real_root."""
    if candidate.is_symlink():
        msg = f"Refusing symlink {label}: {candidate}"
        raise ValueError(msg)
    root_path = Path(real_root)
    for parent in candidate.parents:
        if str(parent) == real_root or parent == root_path:
            break
        if parent.is_symlink():
            msg = f"Refusing symlink segment in {label}: {parent}"
            raise ValueError(msg)


def resolve_within_root(
    raw_path: str | Path,
    *,
    root: Path,
    label: str = "path",
    reject_symlink: bool = True,
) -> Path:
    """Resolve raw_path strictly within root after rejecting control chars and traversal."""
    text = str(raw_path)
    check_raw_path_text(text, label=label)
    real_root = os.path.realpath(root)
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = Path(real_root) / candidate
    if reject_symlink:
        _reject_symlink_segments(candidate, real_root=real_root, label=label)
    real_target = os.path.realpath(candidate)
    if real_target != real_root and not real_target.startswith(real_root + os.sep):
        msg = f"{label} escapes allowed root: {raw_path}"
        raise ValueError(msg)
    return Path(real_target)


def resolve_safe_cli_path(
    raw_path: str,
    *,
    allowed_roots: Sequence[Path],
    label: str = "path",
    reject_symlink: bool = True,
) -> Path:
    """Resolve a CLI file argument and confirm containment within one of allowed_roots."""
    check_raw_path_text(raw_path, label=label)
    if not allowed_roots:
        msg = f"No allowed roots configured for {label}"
        raise ValueError(msg)
    candidate = Path(raw_path)
    if reject_symlink and candidate.is_symlink():
        msg = f"Refusing symlink {label}: {raw_path}"
        raise ValueError(msg)
    real_target = os.path.realpath(candidate)
    for root in allowed_roots:
        real_root = os.path.realpath(root)
        if real_target == real_root or real_target.startswith(real_root + os.sep):
            if reject_symlink:
                _reject_symlink_segments(candidate, real_root=real_root, label=label)
            return Path(real_target)
    msg = f"{label} escapes allowed roots: {raw_path}"
    raise ValueError(msg)
