# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Secret-path and path-traversal guard for read-only repository tools (S14.2, S14.3)."""

from __future__ import annotations

import fnmatch
from typing import Final

from kanban.ops.qa_packet_verifier import SECRET_PATH_PATTERNS

__all__ = [
    "CODE_REPO_BINARY_FILE",
    "CODE_REPO_BINARY_FILE_UNSUPPORTED",
    "CODE_REPO_EXEC_FAILED",
    "CODE_REPO_FILE_NOT_FOUND",
    "CODE_REPO_GREP_PATTERN_INVALID",
    "CODE_REPO_IMAGE_UNSUPPORTED",
    "CODE_REPO_LINE_RANGE_INVALID",
    "CODE_REPO_PATH_INVALID",
    "CODE_REPO_SECRET_PATH_DENIED",
    "CODE_REPO_TIMEOUT",
    "MAX_REPO_PATH_BYTES",
    "SECRET_PATH_PATTERNS",
    "RepoToolPolicyError",
    "is_secret_repo_path",
    "normalize_repo_relpath",
]

CODE_REPO_PATH_INVALID: Final[str] = "REPO_PATH_INVALID"
CODE_REPO_SECRET_PATH_DENIED: Final[str] = "REPO_SECRET_PATH_DENIED"  # noqa: S105
CODE_REPO_TIMEOUT: Final[str] = "REPO_TIMEOUT"
CODE_REPO_EXEC_FAILED: Final[str] = "REPO_EXEC_FAILED"
CODE_REPO_FILE_NOT_FOUND: Final[str] = "REPO_FILE_NOT_FOUND"
CODE_REPO_BINARY_FILE: Final[str] = "REPO_BINARY_FILE"
CODE_REPO_BINARY_FILE_UNSUPPORTED: Final[str] = "REPO_BINARY_FILE_UNSUPPORTED"
CODE_REPO_GREP_PATTERN_INVALID: Final[str] = "REPO_GREP_PATTERN_INVALID"
CODE_REPO_IMAGE_UNSUPPORTED: Final[str] = "REPO_IMAGE_UNSUPPORTED"
CODE_REPO_LINE_RANGE_INVALID: Final[str] = "REPO_LINE_RANGE_INVALID"

MAX_REPO_PATH_BYTES: Final[int] = 512
_ASCII_CTRL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_SURROGATE_LO: Final[int] = 0xD800
_SURROGATE_HI: Final[int] = 0xDFFF
_MOUNT_ROOT: Final[str] = "/workspace/repo"


class RepoToolPolicyError(Exception):
    """Raised when repository tool arguments violate safety boundaries or policy."""

    def __init__(self, code: str, message: str | None = None) -> None:
        """Initialize error with standardized policy code and optional detail message."""
        self.code = code
        self.message = message or code
        super().__init__(f"[{code}] {self.message}" if message else code)


def _validate_raw_path(raw: str) -> None:
    """Validate raw input BEFORE any prefix stripping (fail-closed, strict order)."""
    try:
        raw_len = len(raw.encode("utf-8"))
    except UnicodeEncodeError as exc:
        msg = "Path contains UTF-16 lone surrogate characters"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg) from exc
    if raw_len > MAX_REPO_PATH_BYTES:
        msg = f"Path exceeds maximum allowed length of {MAX_REPO_PATH_BYTES} bytes"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if raw != raw.strip():
        msg = "Path has leading or trailing whitespace"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    for ch in raw:
        code = ord(ch)
        if code < _ASCII_CTRL_LIMIT or code == _ASCII_DEL:
            msg = "Path contains NUL, newline, or ASCII control characters"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
        if _SURROGATE_LO <= code <= _SURROGATE_HI:
            msg = "Path contains UTF-16 lone surrogate characters"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if "\\" in raw:
        msg = "Backslash path separators are forbidden; use forward slash '/'"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if raw.startswith("-"):
        msg = "Path begins with '-' which could be interpreted as a command-line option"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if raw.startswith((":", "^")):
        msg = "Path begins with ':' or '^' which could be interpreted as Git pathspec magic"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)


def _strip_benign_prefix(raw: str) -> str:
    """Strip the mount root, a leading slash, or a leading './'."""
    if raw in (_MOUNT_ROOT, "."):
        return ""
    if raw.startswith(_MOUNT_ROOT + "/"):
        return raw[len(_MOUNT_ROOT) + 1 :]
    if raw.startswith("/"):
        return raw[1:]
    if raw.startswith("./"):
        return raw[2:]
    return raw


def normalize_repo_relpath(raw: str) -> str:
    """Normalize and validate a repository-relative path.

    Strips benign root prefixes ('/', './', '/workspace/repo'), collapses '.' and
    empty segments, and strictly rejects '..', control chars, backslashes, leading
    '-', ':' and '^' Git pathspec magic (before and after stripping and
    normalization), and paths over 512 UTF-8 bytes. Callers must still run
    is_secret_repo_path() on the result. Returns "" for the repo root.

    Raises:
        RepoToolPolicyError: with code "REPO_PATH_INVALID" on any violation.

    """
    raw_val: object = raw
    if not isinstance(raw_val, str):
        msg = f"Path must be a string, got {type(raw_val).__name__}"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

    _validate_raw_path(raw)
    stripped = _strip_benign_prefix(raw)
    if stripped.startswith((":", "^")):
        msg = "Path begins with ':' or '^' after prefix stripping (Git pathspec magic forbidden)"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if not stripped:
        return ""

    kept: list[str] = []
    for segment in stripped.split("/"):
        if segment == "..":
            msg = "Path traversal segment '..' is strictly forbidden"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
        if segment in ("", "."):
            continue
        kept.append(segment)
    norm = "/".join(kept)
    if norm.startswith("-"):
        msg = "Path begins with '-' after normalization"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    if norm.startswith((":", "^")):
        msg = "Path begins with ':' or '^' after normalization (Git pathspec magic forbidden)"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
    return norm


def is_secret_repo_path(relpath: str) -> bool:
    """Check whether a repository path references sensitive configuration or keys.

    Case-insensitively tests the full path, basename, and individual path segments
    against SECRET_PATH_PATTERNS.
    """
    if not relpath:
        return False

    lowered = relpath.strip().lower()
    if lowered == ".git" or lowered.startswith((".git/", ".git\\")):
        return True

    segments = lowered.replace("\\", "/").split("/")
    basename = segments[-1] if segments else ""

    for pattern in SECRET_PATH_PATTERNS:
        pat_lower = pattern.lower()
        # Test full relative path
        if fnmatch.fnmatchcase(lowered, pat_lower):
            return True
        # Test file basename
        if basename and fnmatch.fnmatchcase(basename, pat_lower):
            return True
        # Test each directory / file segment
        for segment in segments:
            if segment and fnmatch.fnmatchcase(segment, pat_lower):
                return True

    return False
