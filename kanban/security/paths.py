# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Path containment and private runtime directory helpers for kanban, mcp, and agent."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

__all__ = [
    "make_private_runtime_dir",
    "resolve_contained_path",
]

_ASCII_SPACE = 32
_ASCII_DEL = 127


def _validate_raw_path_text(raw: str | Path, *, label: str) -> str:
    text = str(raw)
    if not text.strip():
        msg = f"Invalid empty {label}"
        raise ValueError(msg)
    if any(ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in text):
        msg = f"Forbidden control character in {label}"
        raise ValueError(msg)
    return text


def resolve_contained_path(
    base_dir: Path,
    untrusted: str | Path,
    *,
    allow_symlinks: bool = False,
    allow_base: bool = False,
    label: str = "path",
) -> Path:
    """Resolve an untrusted path and enforce strict containment inside base_dir."""
    raw_text = _validate_raw_path_text(untrusted, label=label)
    candidate_raw = Path(raw_text)
    candidate = candidate_raw if candidate_raw.is_absolute() else (base_dir / candidate_raw)

    if not allow_symlinks and candidate.is_symlink():
        msg = f"Symlink refused for {label}: {untrusted}"
        raise ValueError(msg)

    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(candidate)
    base_prefix = real_base if real_base == os.sep else real_base + os.sep
    if real_target != real_base and not real_target.startswith(base_prefix):
        msg = f"{label} escapes base directory: {untrusted}"
        raise ValueError(msg)

    if not allow_base and real_target == real_base:
        msg = f"{label} must refer to an entry inside base directory: {untrusted}"
        raise ValueError(msg)

    resolved = Path(real_target)
    if not resolved.is_relative_to(Path(real_base)):
        msg = f"{label} escapes base directory: {untrusted}"
        raise ValueError(msg)
    return resolved


def make_private_runtime_dir(
    preferred: Path,
    fallback_prefix: str,
    *,
    leaf_subdir: str | None = None,
) -> tuple[Path, Path | None]:
    """Create or return preferred runtime dir (0o700), or private mkdtemp fallback.

    Returns ``(runtime_dir, ephemeral_temp_root)`` where ``ephemeral_temp_root`` is
    ``None`` when ``preferred`` was used, or the created temp directory root so callers
    can remove it during cleanup.
    """
    if leaf_subdir is not None and (
        not leaf_subdir
        or "/" in leaf_subdir
        or "\\" in leaf_subdir
        or leaf_subdir in (".", "..")
        or any(ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in leaf_subdir)
    ):
        msg = f"Invalid leaf_subdir: {leaf_subdir!r}"
        raise ValueError(msg)

    try:
        if not preferred.is_symlink():
            preferred.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.access(preferred, os.W_OK):
                return (preferred, None)
    except OSError:
        pass

    temp_root = Path(tempfile.mkdtemp(prefix=fallback_prefix))
    temp_root.chmod(0o700)
    if leaf_subdir is not None:
        target = temp_root / leaf_subdir
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.chmod(0o700)
        return (target, temp_root)
    return (temp_root, temp_root)
