# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Read-only repository snapshot manager and secret whiteout discovery (S14.3, KB-P5-21)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import re
import shutil
import tarfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self

from agent.tools.repo_path_guard import is_secret_repo_path
from kanban.security.paths import make_private_runtime_dir
from kanban.storage_contracts import resolve_git_mirrors_dir, resolve_run_dir

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "GIT_ARCHIVE_BIN",
    "GIT_ARCHIVE_TIMEOUT_S",
    "MAX_ARCHIVE_BYTES",
    "MAX_GIT_STDERR_BYTES",
    "MAX_WHITEOUT_MOUNTS",
    "RepoSnapshotError",
    "RepoWhiteoutLimitExceededError",
    "RoRepoSnapshotManager",
    "discover_whiteout_targets",
    "validate_execution_id",
    "validate_head_commit",
    "validate_mirror_containment",
    "validate_pbtxt_path",
]

MAX_WHITEOUT_MOUNTS: Final[int] = 256
MAX_ARCHIVE_BYTES: Final[int] = 104_857_600  # 100 MiB
MAX_GIT_STDERR_BYTES: Final[int] = 65_536  # 64 KiB
GIT_ARCHIVE_TIMEOUT_S: Final[float] = 30.0
GIT_ARCHIVE_BIN: Final[str] = "/usr/bin/git"
_ARCHIVE_READ_CHUNK_BYTES: Final[int] = 65_536
_STATIC_GIT_WHITEOUTS: Final[frozenset[str]] = frozenset({".git/config", ".git/hooks"})
_FORBIDDEN_PBTXT_CHARS: Final[frozenset[str]] = frozenset({'"', "'", "\\"})
_ASCII_SPACE: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_RE_VALID_HEAD_COMMIT: Final[re.Pattern[str]] = re.compile(
    r"^(HEAD|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$"
)


def validate_head_commit(head_commit: object) -> str:
    """Strictly validate commit ref against HEAD, 40-hex SHA-1, or 64-hex SHA-256."""
    if not isinstance(head_commit, str) or not _RE_VALID_HEAD_COMMIT.match(head_commit):
        raise RepoSnapshotError(
            code="INVALID_HEAD_COMMIT",
            detail="head_commit must be 'HEAD' or a 40/64-char hexadecimal commit SHA",
        )
    return head_commit


def _build_git_archive_env() -> dict[str, str]:
    """Return scrubbed minimal environment for host git archive invocation."""
    return {
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }


async def _read_bounded_stream(
    stream: asyncio.StreamReader | None,
    max_bytes: int,
    *,
    error_code: str,
    label: str,
) -> bytes:
    """Read subprocess stream in chunks, failing closed immediately if max_bytes is exceeded."""
    if stream is None:
        return b""
    buf = bytearray()
    while True:
        chunk = await stream.read(_ARCHIVE_READ_CHUNK_BYTES)
        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise RepoSnapshotError(
                code=error_code,
                detail=f"git archive {label} exceeded maximum allowed {max_bytes} bytes",
            )
        buf.extend(chunk)
    return bytes(buf)


async def _terminate_subprocess(proc: asyncio.subprocess.Process) -> None:
    """Forcibly kill an unfinished subprocess and reap its exit status."""
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            return
        await proc.wait()


async def _collect_archive_outputs(
    proc: asyncio.subprocess.Process,
    *,
    max_bytes: int,
) -> tuple[bytes, bytes]:
    """Read stdout and stderr from git archive process with strict size caps."""
    has_streams = (
        getattr(proc, "stdout", None) is not None or getattr(proc, "stderr", None) is not None
    )
    if has_streams:
        stdout, stderr = await asyncio.gather(
            _read_bounded_stream(
                proc.stdout,
                max_bytes,
                error_code="GIT_ARCHIVE_TOO_LARGE",
                label="stdout",
            ),
            _read_bounded_stream(
                proc.stderr,
                MAX_GIT_STDERR_BYTES,
                error_code="GIT_ARCHIVE_STDERR_TOO_LARGE",
                label="stderr",
            ),
        )
        await proc.wait()
        return stdout, stderr

    stdout, stderr = await proc.communicate()
    if len(stdout) > max_bytes:
        raise RepoSnapshotError(
            code="GIT_ARCHIVE_TOO_LARGE",
            detail=f"git archive stdout exceeded maximum allowed {max_bytes} bytes",
        )
    if len(stderr) > MAX_GIT_STDERR_BYTES:
        raise RepoSnapshotError(
            code="GIT_ARCHIVE_STDERR_TOO_LARGE",
            detail=f"git archive stderr exceeded maximum allowed {MAX_GIT_STDERR_BYTES} bytes",
        )
    return stdout, stderr


async def _run_git_archive(
    mirror_path: object,
    head_commit: str,
    *,
    max_bytes: int,
    timeout_s: float,
) -> bytes:
    """Execute hardened /usr/bin/git archive with scrubbed env, -- separator, and caps."""
    mirror_str = str(mirror_path)
    if not mirror_str or "\x00" in mirror_str:
        raise RepoSnapshotError(
            code="INVALID_MIRROR_PATH",
            detail="mirror_path must be a non-empty path without null bytes",
        )

    cmd = [
        GIT_ARCHIVE_BIN,
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        f"--git-dir={mirror_str}",
        "archive",
        "--format=tar",
        "--",
        head_commit,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_build_git_archive_env(),
    )
    try:
        async with asyncio.timeout(timeout_s):
            stdout, stderr = await _collect_archive_outputs(proc, max_bytes=max_bytes)
    except TimeoutError as exc:
        await _terminate_subprocess(proc)
        raise RepoSnapshotError(
            code="GIT_ARCHIVE_TIMEOUT",
            detail=f"git archive timed out after {timeout_s}s",
        ) from exc
    except BaseException:
        await _terminate_subprocess(proc)
        raise

    if proc.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip()
        raise RepoSnapshotError(
            code="GIT_ARCHIVE_FAILED",
            detail=f"git archive failed with exit code {proc.returncode}: {err_msg}",
        )
    return stdout


def validate_mirror_containment(
    mirror_path: object,
    allowed_mirror_root: Path | str | None = None,
) -> Path:
    """Resolve mirror_path and enforce containment within allowed_mirror_root (STOR-03)."""
    # CASCADING CONTRACT [STOR-03]: Contain bare git mirror reads to resolved git-mirrors root.
    if not isinstance(mirror_path, (str, Path)) or not str(mirror_path).strip():
        raise RepoSnapshotError(
            code="INVALID_MIRROR_PATH",
            detail="mirror_path must be a non-empty path without null bytes",
        )
    mirror_str = str(mirror_path)
    if "\x00" in mirror_str:
        raise RepoSnapshotError(
            code="INVALID_MIRROR_PATH",
            detail="mirror_path must be a non-empty path without null bytes",
        )
    effective_root = (
        Path(allowed_mirror_root)
        if allowed_mirror_root is not None and str(allowed_mirror_root).strip()
        else resolve_git_mirrors_dir()
    )
    try:
        resolved_root = effective_root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RepoSnapshotError(
            code="INVALID_MIRROR_ROOT",
            detail=f"Allowed mirror root does not exist or cannot be resolved: {effective_root}",
        ) from exc
    if not resolved_root.is_dir():
        raise RepoSnapshotError(
            code="INVALID_MIRROR_ROOT",
            detail=f"Allowed mirror root is not a directory: {resolved_root}",
        )
    try:
        resolved_mirror = Path(mirror_str).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RepoSnapshotError(
            code="INVALID_MIRROR_PATH",
            detail=f"mirror_path does not exist or cannot be resolved: {mirror_str}",
        ) from exc
    if not resolved_mirror.is_dir():
        raise RepoSnapshotError(
            code="INVALID_MIRROR_PATH",
            detail=f"mirror_path is not a directory: {resolved_mirror}",
        )
    if not resolved_mirror.is_relative_to(resolved_root):
        raise RepoSnapshotError(
            code="MIRROR_PATH_OUTSIDE_ROOT",
            detail=f"mirror_path escapes allowed mirror root: {resolved_mirror}",
        )
    return resolved_mirror


def validate_pbtxt_path(raw_path: str, *, field_name: str = "path") -> str:
    """Validate that a filesystem path is safe for unescaped nsjail pbtxt interpolation.

    Rejects empty strings, control characters (including newlines, CR, tabs, NUL),
    quotes, backslashes, and '..' traversal segments.
    """
    if not raw_path:
        raise RepoSnapshotError(
            code="INVALID_PBTXT_PATH",
            detail=f"Empty {field_name} is not permitted in nsjail pbtxt configuration",
        )
    for ch in raw_path:
        code_pt = ord(ch)
        if code_pt < _ASCII_SPACE or code_pt == _ASCII_DEL or ch in _FORBIDDEN_PBTXT_CHARS:
            raise RepoSnapshotError(
                code="INVALID_PBTXT_PATH",
                detail=(
                    f"Unsafe character U+{code_pt:04X} in {field_name}; "
                    "refusing pbtxt interpolation"
                ),
            )
    normalized = raw_path.replace("\\", "/")
    if ".." in normalized.split("/"):
        raise RepoSnapshotError(
            code="INVALID_PBTXT_PATH",
            detail=f"Path traversal segment '..' rejected in {field_name}",
        )
    return raw_path


def validate_execution_id(execution_id: object) -> str:
    """Validate execution_id is a strict canonical UUID string without traversal."""
    if not isinstance(execution_id, str) or not execution_id:
        raise RepoSnapshotError(
            code="INVALID_EXECUTION_ID",
            detail="execution_id must be a non-empty UUID string",
        )
    if not execution_id.isascii() or any(ch.isspace() for ch in execution_id):
        raise RepoSnapshotError(
            code="INVALID_EXECUTION_ID",
            detail="execution_id must be an ASCII UUID string without whitespace",
        )
    try:
        parsed = uuid.UUID(str(execution_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise RepoSnapshotError(
            code="INVALID_EXECUTION_ID",
            detail="execution_id must be a valid UUID",
        ) from exc
    canonical = str(parsed)
    if execution_id.lower() != canonical:
        raise RepoSnapshotError(
            code="INVALID_EXECUTION_ID",
            detail="execution_id must be a canonical hyphenated UUID",
        )
    return validate_pbtxt_path(canonical, field_name="execution_id")


def _validate_execution_id(execution_id: str) -> str:
    """Backwards-compatible alias for validate_execution_id."""
    return validate_execution_id(execution_id)


def _unlink_or_rmtree(candidate: Path) -> None:
    """Delete a file, symlink, or directory, retrying with 0700 parent chmod on EACCES."""
    try:
        if candidate.is_symlink() or candidate.is_file():
            candidate.unlink(missing_ok=True)
        elif candidate.is_dir():
            shutil.rmtree(candidate)
    except PermissionError:
        candidate.parent.chmod(0o700)
        if candidate.is_symlink() or candidate.is_file():
            candidate.unlink(missing_ok=True)
        elif candidate.is_dir():
            shutil.rmtree(candidate)


def _collect_hardlinked_inodes(candidate: Path, secret_inodes: set[tuple[int, int]]) -> None:
    """Record (st_dev, st_ino) for any regular file with st_nlink > 1 under candidate."""
    if candidate.is_symlink():
        return
    if candidate.is_file():
        st = candidate.lstat()
        if st.st_nlink > 1:
            secret_inodes.add((st.st_dev, st.st_ino))
        return
    if candidate.is_dir():
        for root, _dirs, files in os.walk(candidate):
            for fname in files:
                fpath = Path(root) / fname
                if not fpath.is_symlink():
                    st = fpath.lstat()
                    if st.st_nlink > 1:
                        secret_inodes.add((st.st_dev, st.st_ino))


def _sweep_hardlink_aliases(staging_dir: Path, secret_inodes: set[tuple[int, int]]) -> list[str]:
    """Unlink any remaining files in staging_dir that share an inode with a deleted secret."""
    if not secret_inodes:
        return []
    aliases: list[str] = []
    for root, _dirs, files in os.walk(staging_dir):
        rel_root = Path(root).relative_to(staging_dir).as_posix()
        for fname in files:
            fpath = Path(root) / fname
            if fpath.is_symlink():
                continue
            st = fpath.lstat()
            if (st.st_dev, st.st_ino) in secret_inodes:
                _unlink_or_rmtree(fpath)
                aliases.append(fname if rel_root == "." else f"{rel_root}/{fname}")
    return sorted(aliases)


def _purge_discovered_secret_files(
    staging_dir: Path,
    targets: Sequence[str],
    *,
    purged_aliases: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Physically delete discovered .env*/*.pem/*.key secret targets and hardlink aliases.

    Returns (purged_secret_targets, static_git_whiteout_targets).
    """
    staging_root = staging_dir.resolve()
    purged: list[str] = []
    static_whiteouts: list[str] = []
    secret_inodes: set[tuple[int, int]] = set()

    for rel in targets:
        if rel in _STATIC_GIT_WHITEOUTS:
            static_whiteouts.append(rel)
            continue

        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise RepoSnapshotError(
                code="INVALID_SNAPSHOT_TARGET",
                detail="Secret target path escapes snapshot staging directory",
            )
        candidate = staging_dir / rel_path
        parent_resolved = candidate.parent.resolve()
        if not parent_resolved.is_relative_to(staging_root):
            raise RepoSnapshotError(
                code="INVALID_SNAPSHOT_TARGET",
                detail="Secret target parent resolves outside snapshot staging directory",
            )

        _collect_hardlinked_inodes(candidate, secret_inodes)
        _unlink_or_rmtree(candidate)
        purged.append(rel)

    aliases = _sweep_hardlink_aliases(staging_dir, secret_inodes)
    if purged_aliases is not None:
        purged_aliases.extend(aliases)

    return purged, static_whiteouts


def _prepare_staging_dir(base_dir: Path | None, execution_id: str) -> Path:
    """Resolve and validate the per-execution staging directory path."""
    safe_exec_id = validate_execution_id(execution_id)
    if base_dir is not None:
        if base_dir.is_symlink():
            raise RepoSnapshotError(
                code="INVALID_BASE_DIR",
                detail="Snapshot base directory must not be a symlink",
            )
        base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        base_root = base_dir.resolve()
        staging_dir = base_dir / safe_exec_id
    else:
        fallback_root, _ = make_private_runtime_dir(
            resolve_run_dir() / "repo-snapshots",
            "kanban-repo-snapshots-",
        )
        base_root = fallback_root.resolve()
        staging_dir = fallback_root / safe_exec_id
    if staging_dir.is_symlink() or staging_dir.resolve().parent != base_root:
        raise RepoSnapshotError(
            code="INVALID_EXECUTION_ID",
            detail="Staging directory must resolve to a direct child of snapshot base directory",
        )
    return staging_dir


class RepoSnapshotError(Exception):
    """Base error raised for repository snapshot materialization failures."""

    def __init__(self, code: str, detail: str) -> None:
        """Initialize RepoSnapshotError with code and explanatory detail."""
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class RepoWhiteoutLimitExceededError(RepoSnapshotError):
    """Raised when discovered secret files exceed the safe 256 whiteout limit."""

    def __init__(self, count: int, max_limit: int = MAX_WHITEOUT_MOUNTS) -> None:
        """Initialize RepoWhiteoutLimitExceededError with target count and limit."""
        super().__init__(
            code="REPO_WHITEOUT_LIMIT_EXCEEDED",
            detail=(
                f"Discovered secret file count ({count}) exceeds maximum whiteout mount "
                f"limit of {max_limit}. Failing closed to prevent unmasked secret exposure."
            ),
        )
        self.count = count
        self.max_limit = max_limit


def _extract_tar_snapshot(tar_bytes: bytes, staging_dir: Path) -> None:
    """Extract tar archive safely, rejecting hardlinks, symlinks, and escaping members."""
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r") as tf:
        safe_members = []
        for member in tf.getmembers():
            if member.islnk() or member.issym():
                # Reject intra-archive hardlinks and symlinks so secret inodes cannot be aliased.
                continue
            try:
                filtered = tarfile.data_filter(member, str(staging_dir))
                if filtered is not None:
                    safe_members.append(filtered)
            except tarfile.FilterError:
                continue
        tf.extractall(path=staging_dir, members=safe_members, filter="data")


def _is_directory_whiteout_target(snapshot_path: Path, clean_target: str) -> bool:
    """Determine whether a whiteout target represents a directory vs regular file."""
    if snapshot_path.exists():
        candidate = snapshot_path / clean_target
        return candidate.is_dir() and not candidate.is_symlink()
    return clean_target == ".git/hooks" or clean_target.endswith("/")


def discover_whiteout_targets(snapshot_root: Path) -> list[str]:  # noqa: C901
    """Scan repository snapshot and discover all secret files and sensitive Git paths.

    Discovers (case-insensitively):
    - `.git/config` and `.git/hooks` (preserving stub `.git/HEAD`)
    - Any file or directory matching unified `SECRET_PATH_PATTERNS` via `is_secret_repo_path`

    Fails closed with RepoWhiteoutLimitExceededError if discovered targets exceed 256.
    """
    if not snapshot_root.exists() or not snapshot_root.is_dir():
        return []

    discovered: set[str] = set()

    # Always mask .git/config and .git/hooks if .git directory exists
    git_dir = snapshot_root / ".git"
    if git_dir.exists():
        if (git_dir / "config").exists():
            discovered.add(".git/config")
        if (git_dir / "hooks").exists():
            discovered.add(".git/hooks")

    for root, dirs, files in os.walk(snapshot_root):
        rel_root = Path(root).relative_to(snapshot_root).as_posix()
        for filename in files:
            rel_file = filename if rel_root == "." else f"{rel_root}/{filename}"
            if rel_file.startswith(".git/"):
                continue
            if is_secret_repo_path(rel_file) or filename.lower().startswith(".env"):
                discovered.add(rel_file)

        pruned_dirs: list[str] = []
        for dirname in dirs:
            rel_dir = dirname if rel_root == "." else f"{rel_root}/{dirname}"
            if rel_dir == ".git" or rel_dir.startswith(".git/"):
                pruned_dirs.append(dirname)
                continue
            if is_secret_repo_path(rel_dir) or dirname.lower().startswith(".env"):
                discovered.add(rel_dir)
                continue
            pruned_dirs.append(dirname)
        dirs[:] = pruned_dirs

    # Sort deterministically
    sorted_targets = sorted(discovered)

    if len(sorted_targets) > MAX_WHITEOUT_MOUNTS:
        raise RepoWhiteoutLimitExceededError(len(sorted_targets), MAX_WHITEOUT_MOUNTS)

    return sorted_targets


@dataclass
class RoRepoSnapshotManager:
    """Manages detached, read-only repository snapshots with whiteout discovery."""

    execution_id: str
    repo_context: Any = None
    base_dir: Path | None = None
    allowed_mirror_root: Path | str | None = None
    max_archive_bytes: int = MAX_ARCHIVE_BYTES
    git_timeout_s: float = GIT_ARCHIVE_TIMEOUT_S
    _ephemeral_temp_root: Path | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        """Validate execution_id and initialize snapshot directories and whiteout tracking."""
        self.execution_id = validate_execution_id(self.execution_id)
        if self.base_dir is None:
            self.base_dir, self._ephemeral_temp_root = make_private_runtime_dir(
                resolve_run_dir() / "repo-snapshots",
                "kanban-repo-snapshots-",
            )
        self.staging_dir: Path | None = None
        self.whiteout_targets: list[str] = []
        self.purged_secret_targets: list[str] = []
        self.purged_hardlink_aliases: list[str] = []

    async def materialize(self) -> Path | None:
        """Extract a clean detached snapshot of repo_context.head_commit into host staging dir."""
        validate_execution_id(self.execution_id)
        if self.repo_context is None:
            return None

        if isinstance(self.repo_context, dict):
            mirror_path = self.repo_context.get("mirror_path")
            head_commit = self.repo_context.get("head_commit")
        else:
            mirror_path = getattr(self.repo_context, "mirror_path", None)
            head_commit = getattr(self.repo_context, "head_commit", None)

        if not mirror_path or not head_commit:
            return None

        safe_head_commit = validate_head_commit(head_commit)
        safe_mirror_path = validate_mirror_containment(mirror_path, self.allowed_mirror_root)

        staging_dir = _prepare_staging_dir(self.base_dir, self.execution_id)
        if staging_dir.exists():
            self.staging_dir = staging_dir
            self.cleanup()

        self.staging_dir = staging_dir
        self.staging_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

        stdout = await _run_git_archive(
            safe_mirror_path,
            safe_head_commit,
            max_bytes=self.max_archive_bytes,
            timeout_s=self.git_timeout_s,
        )

        # Extract archive safely rejecting symlinks and intra-archive hardlinks
        _extract_tar_snapshot(stdout, self.staging_dir)

        # Create stub .git/HEAD, .git/config, and .git/hooks directory
        git_dir = self.staging_dir / ".git"
        git_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
        (git_dir / "HEAD").write_text(f"{safe_head_commit}\n", encoding="utf-8")
        (git_dir / "config").write_text("", encoding="utf-8")
        (git_dir / "hooks").mkdir(parents=True, exist_ok=True, mode=0o755)

        # Discover and physically unlink secret targets (.env*, *.pem, *.key) + hardlinks
        discovered = discover_whiteout_targets(self.staging_dir)
        aliases: list[str] = []
        purged, static_whiteouts = _purge_discovered_secret_files(
            self.staging_dir, discovered, purged_aliases=aliases
        )
        self.purged_secret_targets = purged
        self.purged_hardlink_aliases = aliases
        self.whiteout_targets = static_whiteouts

        # Apply snapshot root 0555 read-only permissions
        self.staging_dir.chmod(0o555)
        return self.staging_dir

    def discover_whiteout_targets(self) -> list[str]:
        """Return discovered whiteout targets for current snapshot."""
        if self.staging_dir is not None and self.staging_dir.exists():
            return discover_whiteout_targets(self.staging_dir)
        return list(self.whiteout_targets)

    def generate_nsjail_config(
        self,
        staging_path: Path | None = None,
        whiteout_targets: Sequence[str] | None = None,
    ) -> str:
        """Generate nsjail protobuf configuration with 4-layer :ro mounts and 0000 whiteouts."""
        fallback_base = self.base_dir or (resolve_run_dir() / "repo-snapshots")
        snapshot_path = staging_path or self.staging_dir or (fallback_base / "unmaterialized")
        safe_snapshot_path = validate_pbtxt_path(
            snapshot_path.as_posix(),
            field_name="snapshot_path",
        )
        targets = (
            whiteout_targets
            if whiteout_targets is not None
            else (self.whiteout_targets or self.discover_whiteout_targets())
        )

        lines: list[str] = [
            "# nsjail configuration for /workspace/repo snapshot",
            'name: "kanban-cli-pipe-repo"',
            "mode: ONCE",
            'cwd: "/workspace/repo"',
            "",
            "# Primary repository mount: MS_RDONLY | MS_NOEXEC | MS_NOSUID | MS_NODEV",
            "mount {",
            f'    src: "{safe_snapshot_path}"',
            '    dst: "/workspace/repo"',
            "    is_bind: true",
            "    rw: false",
            '    options: "MS_BIND,MS_REC,MS_RDONLY,MS_NODEV,MS_NOSUID,MS_NOEXEC"',
            "    nodev: true",
            "    nosuid: true",
            "    noexec: true",
            "    mandatory: true",
            "}",
            "",
            "# 0000 secret and hook whiteout tmpfs overlays",
        ]

        for target in targets:
            clean_target = validate_pbtxt_path(
                target.lstrip("/"),
                field_name="whiteout_target",
            )
            dst_path = f"/workspace/repo/{clean_target}"
            if _is_directory_whiteout_target(snapshot_path, clean_target):
                lines.extend(
                    [
                        "mount {",
                        f'    dst: "{dst_path}"',
                        '    fstype: "tmpfs"',
                        "    rw: false",
                        '    options: "size=0,mode=0000,MS_RDONLY,MS_NODEV,MS_NOSUID,MS_NOEXEC"',
                        "    nodev: true",
                        "    nosuid: true",
                        "    noexec: true",
                        "    mandatory: true",
                        "}",
                    ]
                )
            else:
                lines.extend(
                    [
                        "mount {",
                        '    src: "/dev/null"',
                        f'    dst: "{dst_path}"',
                        "    is_bind: true",
                        "    rw: false",
                        '    options: "MS_BIND,MS_RDONLY,MS_NODEV,MS_NOSUID,MS_NOEXEC"',
                        "    nodev: true",
                        "    nosuid: true",
                        "    noexec: true",
                        "    mandatory: true",
                        "}",
                    ]
                )

        return "\n".join(lines) + "\n"

    def cleanup(self) -> None:
        """Unconditionally clean up the host staging directory inside base_dir containment."""
        if self.staging_dir is not None and self.staging_dir.exists():
            if self.staging_dir.is_symlink() or (
                self.base_dir is not None
                and self.staging_dir.resolve().parent != self.base_dir.resolve()
            ):
                self.staging_dir = None
                return
            try:
                self.staging_dir.chmod(0o700)
                shutil.rmtree(self.staging_dir, ignore_errors=True)
            except OSError:
                pass
            self.staging_dir = None
        if self._ephemeral_temp_root is not None and self._ephemeral_temp_root.exists():
            with contextlib.suppress(OSError):
                shutil.rmtree(self._ephemeral_temp_root, ignore_errors=True)
            self._ephemeral_temp_root = None

    async def __aenter__(self) -> Self:
        """Enter snapshot context and materialize detached read-only snapshot."""
        await self.materialize()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Exit snapshot context and clean up staging directory."""
        self.cleanup()
