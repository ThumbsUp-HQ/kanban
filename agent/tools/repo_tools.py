# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Read-only bare Git repository toolkit for SDK transition helpers (S14.2)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import re
import signal
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from agent.tools.repo_path_guard import (
    CODE_REPO_BINARY_FILE_UNSUPPORTED,
    CODE_REPO_EXEC_FAILED,
    CODE_REPO_FILE_NOT_FOUND,
    CODE_REPO_GREP_PATTERN_INVALID,
    CODE_REPO_IMAGE_UNSUPPORTED,
    CODE_REPO_LINE_RANGE_INVALID,
    CODE_REPO_PATH_INVALID,
    CODE_REPO_SECRET_PATH_DENIED,
    CODE_REPO_TIMEOUT,
    RepoToolPolicyError,
    is_secret_repo_path,
    normalize_repo_relpath,
)
from kanban.security.scrubber import scrub_text

if TYPE_CHECKING:
    from agent.context.transition_context import RepoContext

__all__ = [
    "DEFAULT_GIT_TIMEOUT_S",
    "MAX_BLOB_READ_BYTES",
    "MAX_DIFF_BASE_REF_LEN",
    "MAX_FILE_READ_LINES_SPAN",
    "MAX_GREP_PATTERN_LEN",
    "MAX_IMAGE_DIMENSION",
    "MAX_IMAGE_PIXELS",
    "MAX_IMAGE_READ_BYTES",
    "MAX_LOG_COMMITS",
    "MAX_OUTPUT_BYTES",
    "MAX_TREE_DEPTH",
    "MAX_TREE_ENTRIES",
    "BareGitRepoToolkit",
    "RepoImageResult",
]

MAX_OUTPUT_BYTES: Final[int] = 65_536  # 64 KiB
DEFAULT_GIT_TIMEOUT_S: Final[float] = 5.0
MAX_TREE_DEPTH: Final[int] = 6
MAX_TREE_ENTRIES: Final[int] = 1000
MAX_FILE_READ_LINES_SPAN: Final[int] = 400
MAX_GREP_PATTERN_LEN: Final[int] = 200
MAX_LOG_COMMITS: Final[int] = 50
MAX_DIFF_BASE_REF_LEN: Final[int] = 120
MAX_BLOB_READ_BYTES: Final[int] = 1_048_576  # 1 MiB
MAX_IMAGE_READ_BYTES: Final[int] = 2_097_152  # 2 MiB
MAX_IMAGE_DIMENSION: Final[int] = 8192
MAX_IMAGE_PIXELS: Final[int] = 16_777_216


@dataclass(frozen=True, slots=True)
class RepoImageResult:
    """Validated raster image blob read from a commit-pinned Git repository."""

    path: str
    mime_type: Literal["image/png", "image/jpeg", "image/webp"]
    data: bytes
    width: int
    height: int
    sha256: str


_RE_SHA: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{40,64}$")
_RE_BASE_REF: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._/~^-]{1,120}$")

_SECRET_PATH_EXCLUDES: Final[tuple[str, ...]] = (
    ":(exclude).env*",
    ":(exclude)*.env",
    ":(exclude)*.pem",
    ":(exclude)*.key",
    ":(exclude)*.p12",
    ":(exclude)*.pfx",
    ":(exclude)*.jks",
    ":(exclude)*id_rsa*",
    ":(exclude)*id_ed25519*",
    ":(exclude)*id_ecdsa*",
    ":(exclude)*/.env*",
    ":(exclude)*/.git/*",
    ":(exclude)*/secrets.*",
    ":(exclude).git",
    ":(exclude).git/*",
    ":(exclude).netrc",
    ":(exclude).npmrc",
    ":(exclude).pypirc",
    ":(exclude).ssh/*",
    ":(exclude)*/.ssh/*",
    ":(exclude).aws/*",
    ":(exclude)*/.aws/*",
    ":(exclude).kube/*",
    ":(exclude)*/.kube/*",
    ":(exclude)*.tfvars",
    ":(exclude)*.tfstate*",
    ":(exclude)*credentials*",
    ":(exclude)*.keystore",
    ":(exclude)secrets.*",
)

_CLEAN_GIT_ENV: Final[dict[str, str]] = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "PATH": "/usr/bin:/bin",
}


def _cap_and_scrub(output_bytes: bytes, max_bytes: int = MAX_OUTPUT_BYTES) -> str:
    """Cap byte length, decode UTF-8 safely, and scrub sensitive secrets."""
    is_truncated = len(output_bytes) > max_bytes
    sliced = output_bytes[:max_bytes]
    text = sliced.decode("utf-8", errors="replace")
    if is_truncated:
        text += "\n[TRUNCATED]"
    return scrub_text(text)


def _require_regular_blob(ls_tree_entry: str, norm_path: str) -> None:
    """Reject trees, git symlinks (120000), and submodules (160000)."""
    meta = ls_tree_entry.split("\t", 1)[0].split()
    mode, kind = [*meta, "", ""][:2]
    if mode not in {"100644", "100755"} or kind != "blob":
        msg = f"Path is not a regular file blob (symlink, submodule, or tree): {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)


def _filter_tree_lines(stdout: bytes, norm_path: str, depth: int) -> list[str]:
    """Filter raw git ls-tree lines by secret paths and maximum depth."""
    filtered_entries: list[str] = []
    seen_dirs: set[str] = set()
    path_prefix = f"{norm_path}/" if norm_path else ""

    for line in stdout.splitlines():
        line_str = line.decode("utf-8", errors="replace").strip()
        if not line_str or "\t" not in line_str:
            continue

        metadata, file_path = line_str.split("\t", 1)
        file_path = file_path.strip()

        if is_secret_repo_path(file_path):
            continue

        if path_prefix:
            if not file_path.startswith(path_prefix) and file_path != norm_path:
                continue
            rel = "" if file_path == norm_path else file_path[len(path_prefix) :]
        else:
            rel = file_path

        if rel.count("/") + 1 > depth:
            dir_rel = "/".join(rel.split("/")[:depth])
            dir_full = f"{path_prefix}{dir_rel}/"
            if dir_full in seen_dirs:
                continue
            seen_dirs.add(dir_full)
            filtered_entries.append(f"040000 tree -\t{dir_full}")
        else:
            filtered_entries.append(f"{metadata}\t{file_path}")
        if len(filtered_entries) >= MAX_TREE_ENTRIES:
            break

    return filtered_entries


def _filter_diff_blocks(diff_text: str) -> str:
    """Drop per-file diff blocks whose path matches a secret pattern."""
    blocks = re.split(r"(?m)^(?=diff --git )", diff_text)
    kept: list[str] = []
    for block in blocks:
        if block.startswith("diff --git "):
            header = block.split("\n", 1)[0]
            paths = [
                p[2:] for p in header[len("diff --git ") :].split(" ") if p[:2] in ("a/", "b/")
            ]
            if any(is_secret_repo_path(p) for p in paths):
                continue
        kept.append(block)
    return "".join(kept)


def _parse_png_dims(data: bytes, norm_path: str) -> tuple[int, int]:
    """Passively extract PNG dimensions from the IHDR chunk."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":  # noqa: PLR2004
        msg = f"Invalid or truncated PNG image: {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


_JPEG_MARKER_PREFIX: Final[int] = 0xFF


def _parse_jpeg_dims(data: bytes, norm_path: str) -> tuple[int, int]:  # noqa: C901
    """Passively scan JPEG markers to extract SOF dimensions."""
    if len(data) < 4 or data[:3] != b"\xff\xd8\xff" or not data.endswith(b"\xff\xd9"):  # noqa: PLR2004
        msg = f"Invalid or truncated JPEG image: {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != _JPEG_MARKER_PREFIX:
            break
        while pos < n and data[pos] == _JPEG_MARKER_PREFIX:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD8:  # noqa: PLR2004
            continue
        if marker in (0xD9, 0xDA):
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:  # noqa: PLR2004
            msg = f"Malformed JPEG marker segment in: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
        segment = data[pos : pos + seg_len]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # noqa: PLR2004
            if len(segment) < 7:  # noqa: PLR2004
                msg = f"Truncated JPEG SOF segment in: {norm_path}"
                raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
            height, width = struct.unpack(">HH", segment[3:7])
            return int(width), int(height)
        pos += seg_len
    msg = f"JPEG SOF dimension marker not found in: {norm_path}"
    raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)


def _parse_webp_dims(data: bytes, norm_path: str) -> tuple[int, int]:
    """Passively parse RIFF WebP VP8/VP8L/VP8X header to extract dimensions."""
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":  # noqa: PLR2004
        msg = f"Invalid or truncated WebP image: {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
    chunk = data[12:16]
    if chunk == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            msg = f"Invalid VP8 keyframe signature in WebP image: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
        raw_w, raw_h = struct.unpack("<HH", data[26:30])
        return raw_w & 0x3FFF, raw_h & 0x3FFF
    if chunk == b"VP8L":
        if data[20] != 0x2F:  # noqa: PLR2004
            msg = f"Invalid VP8L signature in WebP image: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    msg = f"Unsupported WebP chunk in: {norm_path}"
    raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)


_XML_HTML_PREFIXES: Final[tuple[bytes, ...]] = (b"<svg", b"<?xml", b"<!doctype", b"<html")


def _inspect_raster_image(
    data: bytes,
    norm_path: str,
) -> tuple[Literal["image/png", "image/jpeg", "image/webp"], int, int]:
    """Passively validate raster image headers and dimensions without decoding pixels."""
    lower_path = norm_path.lower()
    if lower_path.endswith((".svg", ".svgz")):
        msg = (
            "Vector SVG images are not supported by repo_view_image "
            f"(use repo_read_file): {norm_path}"
        )
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)

    head_lower = data[:512].lstrip().lower()
    if head_lower.startswith(_XML_HTML_PREFIXES):
        msg = f"XML/HTML/SVG payload rejected by repo_view_image: {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)

    mime_type: Literal["image/png", "image/jpeg", "image/webp"]
    if lower_path.endswith(".png"):
        mime_type = "image/png"
        width, height = _parse_png_dims(data, norm_path)
    elif lower_path.endswith((".jpg", ".jpeg")):
        mime_type = "image/jpeg"
        width, height = _parse_jpeg_dims(data, norm_path)
    elif lower_path.endswith(".webp"):
        mime_type = "image/webp"
        width, height = _parse_webp_dims(data, norm_path)
    else:
        msg = f"Unsupported image extension (expected .png, .jpg, .jpeg, or .webp): {norm_path}"
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)

    if (
        width < 1
        or height < 1
        or width > MAX_IMAGE_DIMENSION
        or height > MAX_IMAGE_DIMENSION
        or width * height > MAX_IMAGE_PIXELS
    ):
        msg = (
            f"Image dimensions {width}x{height} exceed allowed bounds "
            f"(max {MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION}, {MAX_IMAGE_PIXELS} px): {norm_path}"
        )
        raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)

    return mime_type, width, height


class BareGitRepoToolkit:
    """Read-only bare Git repository toolkit executing against a pinned commit."""

    def __init__(
        self,
        mirror_path: Path | str,
        head_commit: str,
        *,
        timeout_s: float = DEFAULT_GIT_TIMEOUT_S,
        allowed_mirror_root: Path | str | None = None,
    ) -> None:
        """Initialize bare Git repo toolkit with mirror path and head commit.

        Args:
            mirror_path: Path to bare git repository mirror.
            head_commit: Pinned 40 or 64-hex commit hash.
            timeout_s: Per-command timeout in seconds.
            allowed_mirror_root: When set, the resolved mirror must live beneath this root.

        """
        if not str(mirror_path).strip():
            msg = "Bare repository mirror path is empty"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
        try:
            self.mirror_path = Path(mirror_path).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            msg = f"Bare repository mirror path does not exist: {mirror_path}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg) from exc
        if not self.mirror_path.is_dir():
            msg = f"Bare repository mirror path is not a directory: {self.mirror_path}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
        if allowed_mirror_root is not None:
            try:
                root = Path(allowed_mirror_root).resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                msg = "Allowed mirror root does not exist"
                raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg) from exc
            if not self.mirror_path.is_relative_to(root):
                msg = f"Mirror path escapes allowed mirror root: {self.mirror_path}"
                raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        cleaned_head = head_commit.strip()
        if not _RE_SHA.match(cleaned_head):
            msg = f"Invalid head_commit hash format (expected 40/64 hex): {head_commit!r}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
        self.head_commit = cleaned_head
        self.timeout_s = timeout_s

    @classmethod
    def from_repo_context(
        cls,
        repo_ctx: RepoContext,
        *,
        timeout_s: float = DEFAULT_GIT_TIMEOUT_S,
        allowed_mirror_root: Path | str | None = None,
    ) -> BareGitRepoToolkit:
        """Construct toolkit from a validated RepoContext."""
        mirror = repo_ctx.mirror_path or repo_ctx.mount_path
        return cls(
            mirror_path=mirror,
            head_commit=repo_ctx.head_commit,
            timeout_s=timeout_s,
            allowed_mirror_root=allowed_mirror_root,
        )

    async def _exec_git(self, *args: str) -> tuple[int, bytes, bytes]:
        """Execute a git subcommand inside the bare repository with strict hardening."""
        cmd = [
            "git",
            f"--git-dir={self.mirror_path}",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.allow=never",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "diff.external=false",
            *args,
        ]

        proc: asyncio.subprocess.Process | None = None
        try:
            async with asyncio.timeout(self.timeout_s):
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=_CLEAN_GIT_ENV,
                    start_new_session=True,
                )
                stdout, stderr = await proc.communicate()
                return proc.returncode if proc.returncode is not None else -1, stdout, stderr
        except (TimeoutError, asyncio.CancelledError) as exc:
            if proc is not None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    await asyncio.shield(proc.wait())
            if isinstance(exc, asyncio.CancelledError):
                raise
            msg = f"Git subprocess execution timed out after {self.timeout_s}s: {' '.join(cmd[:6])}"
            raise RepoToolPolicyError(CODE_REPO_TIMEOUT, msg) from exc
        except OSError as exc:
            msg = f"Failed to spawn git subprocess: {exc}"
            raise RepoToolPolicyError(CODE_REPO_EXEC_FAILED, msg) from exc

    async def repo_tree(self, path: str = "", max_depth: int = 3) -> str:
        """List repository files up to max_depth, filtering secret paths."""
        norm_path = normalize_repo_relpath(path) if path else ""
        if norm_path and is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        depth = max(1, min(MAX_TREE_DEPTH, int(max_depth)))

        cmd_args = ["ls-tree", "-r", "--full-tree", "--end-of-options", self.head_commit]
        cmd_args.extend(["--", norm_path] if norm_path else [])

        rc, stdout, stderr = await self._exec_git(*cmd_args)
        if rc != 0:
            err_msg = scrub_text(stderr.decode("utf-8", errors="replace").strip())
            msg = f"repo_tree failed (exit {rc}): {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_EXEC_FAILED, msg)

        filtered_entries = _filter_tree_lines(stdout, norm_path, depth)
        if norm_path and not filtered_entries:
            return f"[PATH_NOT_FOUND_OR_EMPTY path={norm_path}]"
        joined = "\n".join(filtered_entries)
        if len(filtered_entries) >= MAX_TREE_ENTRIES:
            joined += f"\n[TRUNCATED after {MAX_TREE_ENTRIES} entries - pass a narrower path]"
        return _cap_and_scrub(joined.encode("utf-8"))

    async def _require_blob_size_ok(
        self,
        blob_ref: str,
        norm_path: str,
        *,
        max_bytes: int = MAX_BLOB_READ_BYTES,
        size_error_code: str = CODE_REPO_PATH_INVALID,
    ) -> None:
        """Raise if the blob is missing or exceeds max_bytes."""
        rc_sz, out_sz, _err_sz = await self._exec_git(
            "cat-file", "-s", "--end-of-options", blob_ref
        )
        try:
            blob_size = int(out_sz.decode("ascii", errors="replace").strip())
        except ValueError:
            blob_size = -1
        if rc_sz != 0 or blob_size < 0:
            msg = f"File '{norm_path}' not found at {self.head_commit}"
            raise RepoToolPolicyError(CODE_REPO_FILE_NOT_FOUND, msg)
        if blob_size > max_bytes:
            msg = f"File too large ({blob_size} bytes > {max_bytes}): {norm_path}"
            raise RepoToolPolicyError(size_error_code, msg)

    async def repo_view_image(self, path: str) -> RepoImageResult:
        """Read and passively validate a commit-pinned raster image (PNG/JPEG/WebP)."""
        norm_path = normalize_repo_relpath(path)
        if not norm_path:
            msg = "Image path cannot be empty"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        if is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        rc_ls, out_ls, _err_ls = await self._exec_git(
            "ls-tree", "--end-of-options", self.head_commit, "--", norm_path
        )
        entry = out_ls.decode("utf-8", errors="replace").strip()
        if rc_ls != 0 or not entry:
            msg = f"Image '{norm_path}' not found at {self.head_commit}"
            raise RepoToolPolicyError(CODE_REPO_FILE_NOT_FOUND, msg)
        _require_regular_blob(entry, norm_path)

        blob_ref = f"{self.head_commit}:{norm_path}"
        await self._require_blob_size_ok(
            blob_ref,
            norm_path,
            max_bytes=MAX_IMAGE_READ_BYTES,
            size_error_code=CODE_REPO_IMAGE_UNSUPPORTED,
        )

        rc, stdout, stderr = await self._exec_git("cat-file", "-p", "--end-of-options", blob_ref)
        if rc != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()
            msg = f"Image '{norm_path}' not found at {self.head_commit}: {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_FILE_NOT_FOUND, msg)

        if len(stdout) > MAX_IMAGE_READ_BYTES:
            msg = f"Image too large ({len(stdout)} bytes > {MAX_IMAGE_READ_BYTES}): {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_IMAGE_UNSUPPORTED, msg)

        mime_type, width, height = _inspect_raster_image(stdout, norm_path)
        digest = hashlib.sha256(stdout).hexdigest()
        return RepoImageResult(
            path=norm_path,
            mime_type=mime_type,
            data=stdout,
            width=width,
            height=height,
            sha256=digest,
        )

    async def repo_read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> str:
        """Read a slice of lines from a commit-pinned file in the repository."""
        norm_path = normalize_repo_relpath(path)
        if not norm_path:
            msg = "File path cannot be empty"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        if is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        start = int(start_line)
        end = int(end_line)
        if start < 1 or end < start or (end - start) >= MAX_FILE_READ_LINES_SPAN:
            msg = (
                f"Invalid line range (start={start}, end={end}): "
                f"must satisfy 1 <= start <= end and (end - start) < {MAX_FILE_READ_LINES_SPAN} "
                f"(max span {MAX_FILE_READ_LINES_SPAN} lines, e.g. start_line=1, "
                f"end_line={MAX_FILE_READ_LINES_SPAN})"
            )
            raise RepoToolPolicyError(CODE_REPO_LINE_RANGE_INVALID, msg)

        rc_ls, out_ls, _err_ls = await self._exec_git(
            "ls-tree", "--end-of-options", self.head_commit, "--", norm_path
        )
        entry = out_ls.decode("utf-8", errors="replace").strip()
        if rc_ls != 0 or not entry:
            msg = f"File '{norm_path}' not found at {self.head_commit}"
            raise RepoToolPolicyError(CODE_REPO_FILE_NOT_FOUND, msg)
        if entry.split("\t", 1)[0].split()[:2] == ["040000", "tree"]:
            listing = await self.repo_tree(path=norm_path, max_depth=1)
            return f"Directory '{norm_path}' (pass a file path below to repo_read_file):\n{listing}"
        _require_regular_blob(entry, norm_path)

        blob_ref = f"{self.head_commit}:{norm_path}"
        await self._require_blob_size_ok(blob_ref, norm_path)

        rc, stdout, stderr = await self._exec_git("cat-file", "-p", "--end-of-options", blob_ref)
        if rc != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()
            msg = f"File '{norm_path}' not found at {self.head_commit}: {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_FILE_NOT_FOUND, msg)

        stdout = stdout[:MAX_BLOB_READ_BYTES]
        if b"\0" in stdout:
            msg = f"Binary file unsupported: {norm_path} (use repo_view_image for .png/.jpg/.webp)"
            raise RepoToolPolicyError(CODE_REPO_BINARY_FILE_UNSUPPORTED, msg)

        text = stdout.decode("utf-8", errors="replace")
        return self._format_file_slice(norm_path, text.splitlines(), start, end)

    @staticmethod
    def _format_file_slice(norm_path: str, lines: list[str], start: int, end: int) -> str:
        """Format a 1-indexed file slice with line-total header and pagination footer."""
        total_lines = len(lines)
        if total_lines == 0:
            return _cap_and_scrub(f"[File: {norm_path} | Empty file (0 lines)]".encode())

        if start > total_lines:
            msg = (
                f"[File: {norm_path} | Requested start_line={start} "
                f"exceeds total_lines={total_lines}]"
            )
            return _cap_and_scrub(msg.encode())

        actual_end = min(end, total_lines)
        header = f"[File: {norm_path} | Showing lines {start}-{actual_end} of {total_lines}]"
        selected_lines = lines[start - 1 : actual_end]
        formatted_lines = [
            f"{start + idx:4d} | {line_content}" for idx, line_content in enumerate(selected_lines)
        ]
        if actual_end < total_lines:
            next_start = actual_end + 1
            next_end = min(total_lines, actual_end + 200)
            footer = (
                f"[... {total_lines - actual_end} more lines below "
                f"(lines {next_start}-{total_lines}) - "
                f'call repo_read_file(path="{norm_path}", start_line={next_start}, '
                f"end_line={next_end}) or repo_grep to inspect]"
            )
        else:
            footer = f"[EOF - line {total_lines} of {total_lines}]"

        formatted = "\n".join([header, *formatted_lines, footer])
        return _cap_and_scrub(formatted.encode())

    async def repo_grep(self, pattern: str, path: str = "") -> str:
        """Search commit-pinned files for literal string pattern."""
        if not (1 <= len(pattern) <= MAX_GREP_PATTERN_LEN):
            msg = f"Pattern length must be between 1 and {MAX_GREP_PATTERN_LEN} characters"
            raise RepoToolPolicyError(CODE_REPO_GREP_PATTERN_INVALID, msg)

        norm_path = normalize_repo_relpath(path) if path else ""
        if norm_path and is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        # git 2.39 (CI base image) rejects --end-of-options for grep; refuse option-like revs.
        if self.head_commit.startswith("-"):
            msg = "Invalid head commit"
            raise RepoToolPolicyError(CODE_REPO_GREP_PATTERN_INVALID, msg)

        cmd_args = [
            "grep",
            "-I",
            "-n",
            "--fixed-strings",
            "--max-count=50",
            "-e",
            pattern,
            self.head_commit,
            "--",
        ]
        cmd_args.append(norm_path or ".")
        cmd_args.extend(_SECRET_PATH_EXCLUDES)

        rc, stdout, stderr = await self._exec_git(*cmd_args)
        if rc == 1:
            # Exit code 1 means pattern not found (clean)
            return f"[0 matches for pattern {pattern!r} in {norm_path or '.'}]"
        if rc != 0:
            err_msg = scrub_text(stderr.decode("utf-8", errors="replace").strip())
            msg = f"repo_grep failed (exit {rc}): {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_EXEC_FAILED, msg)

        prefix_to_strip = f"{self.head_commit}:"
        filtered_lines: list[str] = []

        for line in stdout.splitlines():
            line_str = line.decode("utf-8", errors="replace").strip()
            if not line_str:
                continue

            line_str = line_str.removeprefix(prefix_to_strip)

            # Split path:line_num:match
            rel_file = line_str.split(":", 1)[0]
            if is_secret_repo_path(rel_file):
                continue

            filtered_lines.append(line_str)

        if not filtered_lines:
            return _cap_and_scrub(
                f"[0 matches for pattern {pattern!r} in {norm_path or '.'}]".encode()
            )

        joined = "\n".join(filtered_lines)
        return _cap_and_scrub(joined.encode("utf-8"))

    async def repo_git_log(self, path: str = "", max_commits: int = 20) -> str:
        """Retrieve commit log history leading up to head_commit."""
        norm_path = normalize_repo_relpath(path) if path else ""
        if norm_path and is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        commits_limit = max(1, min(MAX_LOG_COMMITS, int(max_commits)))

        cmd_args = [
            "log",
            f"-n{commits_limit}",
            "--format=%H%x09%ad%x09%an%x09%s%x09%G?%x09%GS%x09%GK",
            "--date=iso-strict",
            "--end-of-options",
            self.head_commit,
        ]
        cmd_args.append("--")
        cmd_args.append(norm_path or ".")
        cmd_args.extend(_SECRET_PATH_EXCLUDES)

        rc, stdout, stderr = await self._exec_git(*cmd_args)
        if rc != 0:
            err_msg = scrub_text(stderr.decode("utf-8", errors="replace").strip())
            msg = f"repo_git_log failed (exit {rc}): {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_EXEC_FAILED, msg)

        return _cap_and_scrub(stdout)

    async def repo_git_diff(self, base_ref: str, path: str = "") -> str:
        """Generate unified diff between base_ref and head_commit excluding secret files."""
        if not (1 <= len(base_ref) <= MAX_DIFF_BASE_REF_LEN):
            msg = f"base_ref length must be between 1 and {MAX_DIFF_BASE_REF_LEN}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        if not _RE_BASE_REF.match(base_ref) or ".." in base_ref or base_ref.startswith("-"):
            msg = f"Invalid base_ref syntax: {base_ref}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        # Resolve base_ref to 40/64 hex sha
        rc_rev, stdout_rev, stderr_rev = await self._exec_git(
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{base_ref}^{{commit}}",
        )
        if rc_rev != 0:
            err_msg = stderr_rev.decode("utf-8", errors="replace").strip()
            msg = f"Base ref '{base_ref}' cannot be resolved to a commit: {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)

        base_sha = stdout_rev.decode("utf-8", errors="replace").strip()

        norm_path = normalize_repo_relpath(path) if path else ""
        if norm_path and is_secret_repo_path(norm_path):
            msg = f"Access to secret path denied: {norm_path}"
            raise RepoToolPolicyError(CODE_REPO_SECRET_PATH_DENIED, msg)

        cmd_args = [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--unified=3",
            "--end-of-options",
            base_sha,
            self.head_commit,
        ]
        if norm_path:
            cmd_args.extend(["--", norm_path])
        else:
            cmd_args.append("--")

        cmd_args.extend(_SECRET_PATH_EXCLUDES)

        rc, stdout, stderr = await self._exec_git(*cmd_args)
        if rc != 0:
            err_msg = scrub_text(stderr.decode("utf-8", errors="replace").strip())
            msg = f"repo_git_diff failed (exit {rc}): {err_msg}"
            raise RepoToolPolicyError(CODE_REPO_EXEC_FAILED, msg)

        filtered = _filter_diff_blocks(stdout.decode("utf-8", errors="replace"))
        return _cap_and_scrub(filtered.encode("utf-8"))
