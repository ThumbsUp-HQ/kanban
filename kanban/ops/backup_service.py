"""Backup creation, verification, and restore service.

Produces AES-256-GCM encrypted pg_dump custom archives with manifest validation,
tamper detection, zero-shell subprocess execution, and post-restore integrity auditing.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import contextlib
import dataclasses
import errno
import hashlib
import json
import logging
import os
import posixpath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from kanban.ops.backup_crypto import (
    BackupIntegrityError,
    KeySource,
    decrypt_stream,
    encrypt_stream,
)
from kanban.security.keys import KEY_LENGTH_BYTES, KeyMaterialError, load_key_material
from kanban.standalone.export_service import decrypt_backup

if TYPE_CHECKING:
    from collections.abc import Coroutine, Iterator

    from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger("kanban.ops.backup_service")

MANIFEST_FORMAT_VERSION: Final[int] = 1
CANONICAL_PG_DUMP_PATH: Final[str] = "/usr/lib/postgresql/16/bin/pg_dump"
CANONICAL_PG_RESTORE_PATH: Final[str] = "/usr/lib/postgresql/16/bin/pg_restore"
_TRUSTED_SYSTEM_BIN_DIRS: Final[tuple[str, ...]] = ("/usr/bin", "/usr/local/bin")
_TEMP_ROOT_PATHS: Final[tuple[str, ...]] = (
    "/tmp",  # noqa: S108 - denylist of world-writable temp roots
    "/var/tmp",  # noqa: S108 - denylist of world-writable temp roots
    "/dev/shm",  # noqa: S108 - denylist of world-writable temp roots
)
FILE_MODE_PRIVATE: Final[int] = 0o600
DIR_MODE_PRIVATE: Final[int] = 0o700
MAX_CARRYOVER_FILE_BYTES: Final[int] = 65536
MAX_BACKUP_TAR_MEMBERS: int = 100_000
MAX_BACKUP_TAR_EXTRACTED_BYTES: int = 4 * 1024 * 1024 * 1024  # 4 GiB
_WORKSPACES_COPY_RE: Final[re.Pattern[str]] = re.compile(
    r'^COPY\s+(?:"?public"?\.)?"?workspaces"?\b.*\bFROM\s+stdin;$'
)


class BackupError(Exception):
    """Base exception for backup service errors."""


class RestoreError(BackupError):
    """Base exception for restore service errors."""


class TargetDatabaseNotEmptyError(RestoreError):
    """Raised when attempting to restore into a non-empty database without confirmation."""


class RestoreVerificationError(RestoreError):
    """Raised when post-restore cryptographic, schema, or integrity assertions fail."""


@dataclass(frozen=True)
class BackupManifest:
    """Metadata manifest bundled inside the encrypted backup archive."""

    format_version: int
    created_at: str
    alembic_revision: str
    pg_server_version: str
    sha256_pgdump: str
    sha256_attachments_index: str
    includes_keyring_secrets: bool
    attachments_count: int = 0
    workspaces_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert manifest to JSON-serializable dictionary."""
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BackupManifest:
        """Construct BackupManifest from dictionary with validation."""
        fmt = data.get("format_version")
        if fmt != MANIFEST_FORMAT_VERSION:
            msg = f"Unsupported backup manifest format_version: {fmt}"
            raise BackupIntegrityError(msg)
        raw_ws_count = data.get("workspaces_count")
        workspaces_count = int(raw_ws_count) if raw_ws_count is not None else None
        return cls(
            format_version=int(data["format_version"]),
            created_at=str(data["created_at"]),
            alembic_revision=str(data["alembic_revision"]),
            pg_server_version=str(data["pg_server_version"]),
            sha256_pgdump=str(data["sha256_pgdump"]),
            sha256_attachments_index=str(data.get("sha256_attachments_index", "")),
            includes_keyring_secrets=bool(data.get("includes_keyring_secrets", False)),
            attachments_count=int(data.get("attachments_count", 0)),
            workspaces_count=workspaces_count,
        )


@dataclass(frozen=True)
class BackupSummary:
    """Summary report returned following successful backup creation."""

    archive_path: Path
    manifest: BackupManifest
    size_bytes: int
    plain_bytes: int
    duration_seconds: float


@dataclass(frozen=True)
class RestoreReport:
    """Summary report returned following successful database restore."""

    archive_path: Path
    target_db_url: str
    manifest: BackupManifest
    workspaces_verified: int
    links_audited: int
    secrets_restored: bool
    attachments_restored: int
    duration_seconds: float


def _temp_root_paths() -> tuple[Path, ...]:
    """Return raw and resolved Path objects for known temporary directories."""
    roots: list[Path] = []
    seen: set[Path] = set()
    for raw in (*_TEMP_ROOT_PATHS, tempfile.gettempdir()):
        path_obj = Path(raw)
        variants = [path_obj]
        with contextlib.suppress(OSError):
            variants.append(path_obj.resolve())
        for variant in variants:
            if variant not in seen:
                seen.add(variant)
                roots.append(variant)
    return tuple(roots)


def _has_private_temp_boundary(path: Path, temp_root: Path, euid: int) -> bool:
    """Return True when a path under temp_root is isolated by an euid-owned 0700 dir."""
    cur = path.parent
    while cur not in (temp_root, cur.parent):
        try:
            st = os.lstat(cur)
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return False
        if st.st_uid not in (0, euid) or (st.st_mode & 0o022) != 0:
            return False
        if st.st_uid == euid and (st.st_mode & 0o077) == 0:
            return True
        cur = cur.parent
    return False


def _path_variants(candidate: Path) -> list[Path]:
    """Return normalized and resolved Path variants for containment checks."""
    variants: list[Path] = [Path(posixpath.normpath(str(candidate)))]
    with contextlib.suppress(OSError):
        resolved = candidate.resolve()
        if resolved not in variants:
            variants.append(resolved)
    return variants


def _in_temp_root(path: Path, temp_roots: tuple[Path, ...]) -> bool:
    """Return True when path or its resolved target resides inside any temp root."""
    return any(
        variant == root or variant.is_relative_to(root)
        for variant in _path_variants(path)
        for root in temp_roots
    )


def _is_safe_from_temp_hijack(
    candidate: Path,
    temp_roots: tuple[Path, ...],
    euid: int,
) -> bool:
    """Verify candidate is outside temp roots or isolated under an euid-owned 0700 dir."""
    for variant in _path_variants(candidate):
        for root in temp_roots:
            if (variant == root or variant.is_relative_to(root)) and not _has_private_temp_boundary(
                variant, root, euid
            ):
                return False
    return True


def _lstat_regular_non_symlink(
    candidate: Path,
    *,
    error_cls: type[BackupError],
    raw_value: str,
) -> os.stat_result:
    """Stat candidate via lstat and verify it is a regular non-symlink file."""
    if candidate.is_symlink():
        msg = f"PostgreSQL binary override must not be a symlink: {raw_value}"
        raise error_cls(msg)
    try:
        st = os.lstat(candidate)
    except OSError as err:
        msg = f"PostgreSQL binary override does not exist or cannot be stat'd: {raw_value}"
        raise error_cls(msg) from err
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        msg = f"PostgreSQL binary override must be a regular non-symlink file: {raw_value}"
        raise error_cls(msg)
    return st


def _validate_override_parent(
    parent: Path,
    euid: int,
    *,
    error_cls: type[BackupError],
    raw_value: str,
) -> None:
    """Verify override parent directory is a real directory with safe ownership and perms."""
    try:
        parent_st = os.lstat(parent)
    except OSError as err:
        msg = f"PostgreSQL binary override parent directory cannot be stat'd: {raw_value}"
        raise error_cls(msg) from err
    if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
        msg = f"PostgreSQL binary override parent must be a real directory: {raw_value}"
        raise error_cls(msg)
    if parent_st.st_uid not in (0, euid) or (parent_st.st_mode & 0o022) != 0:
        msg = f"PostgreSQL binary override parent directory has unsafe ownership/perms: {raw_value}"
        raise error_cls(msg)


def _validate_pg_override(raw_value: str, *, error_cls: type[BackupError]) -> str:
    """Validate an explicit KB_PG_DUMP_BIN / KB_PG_RESTORE_BIN override path fail-closed."""
    if not raw_value.strip() or "\x00" in raw_value:
        msg = "PostgreSQL binary override path must be a non-empty valid path"
        raise error_cls(msg)

    candidate = Path(raw_value)
    if not candidate.is_absolute():
        msg = f"PostgreSQL binary override must be an absolute path: {raw_value}"
        raise error_cls(msg)

    st = _lstat_regular_non_symlink(candidate, error_cls=error_cls, raw_value=raw_value)
    euid = os.geteuid()
    if st.st_uid not in (0, euid):
        msg = f"PostgreSQL binary override has untrusted owner uid={st.st_uid}: {raw_value}"
        raise error_cls(msg)
    if (st.st_mode & 0o022) != 0:
        msg = f"PostgreSQL binary override must not be group/world-writable: {raw_value}"
        raise error_cls(msg)

    _validate_override_parent(candidate.parent, euid, error_cls=error_cls, raw_value=raw_value)
    if not _is_safe_from_temp_hijack(candidate, _temp_root_paths(), euid):
        msg = f"PostgreSQL binary override resides in unprotected temporary directory: {raw_value}"
        raise error_cls(msg)

    return str(candidate)


def _resolve_system_target(candidate: Path, temp_roots: tuple[Path, ...]) -> Path | None:
    """Resolve candidate symlink if present and ensure target is outside temp roots."""
    if not candidate.is_symlink():
        return candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    return None if _in_temp_root(resolved, temp_roots) else resolved


def _is_trusted_system_binary(
    candidate: Path,
    temp_roots: tuple[Path, ...],
    *,
    require_is_file_check: bool = True,
) -> bool:
    """Verify candidate is a root-owned system binary outside temporary directories."""
    if not candidate.is_absolute() or _in_temp_root(candidate, temp_roots):
        return False
    if require_is_file_check and not candidate.is_file():
        return False

    target = _resolve_system_target(candidate, temp_roots)
    if target is None:
        return False

    try:
        st = os.lstat(target)
        parent_st = os.lstat(candidate.parent)
        target_parent_st = os.lstat(target.parent) if target != candidate else parent_st
    except FileNotFoundError:
        return True
    except OSError:
        return False

    return (
        stat.S_ISREG(st.st_mode)
        and st.st_uid == 0
        and (st.st_mode & 0o022) == 0
        and parent_st.st_uid == 0
        and (parent_st.st_mode & 0o022) == 0
        and target_parent_st.st_uid == 0
        and (target_parent_st.st_mode & 0o022) == 0
    )


def _resolve_pg_binary(
    *,
    binary_name: str,
    env_var: str,
    canonical_path: str,
    error_cls: type[BackupError],
) -> str:
    """Resolve a PostgreSQL client binary from validated override or trusted system paths."""
    env_override = os.environ.get(env_var)
    if env_override is not None and env_override != "":
        return _validate_pg_override(env_override, error_cls=error_cls)

    temp_roots = _temp_root_paths()
    canonical = Path(canonical_path)
    if _is_trusted_system_binary(canonical, temp_roots, require_is_file_check=True):
        return str(canonical)

    which_bin = shutil.which(binary_name)
    if which_bin and _is_trusted_system_binary(
        Path(which_bin), temp_roots, require_is_file_check=False
    ):
        return which_bin

    for system_dir in _TRUSTED_SYSTEM_BIN_DIRS:
        fallback = Path(system_dir) / binary_name
        if _is_trusted_system_binary(fallback, temp_roots, require_is_file_check=True):
            return str(fallback)

    return canonical_path


def resolve_pg_dump_bin() -> str:
    """Locate pg_dump binary using validated override or root-owned system paths."""
    return _resolve_pg_binary(
        binary_name="pg_dump",
        env_var="KB_PG_DUMP_BIN",
        canonical_path=CANONICAL_PG_DUMP_PATH,
        error_cls=BackupError,
    )


def resolve_pg_restore_bin() -> str:
    """Locate pg_restore binary using validated override or root-owned system paths."""
    return _resolve_pg_binary(
        binary_name="pg_restore",
        env_var="KB_PG_RESTORE_BIN",
        canonical_path=CANONICAL_PG_RESTORE_PATH,
        error_cls=RestoreError,
    )


def _compute_file_sha256(path: Path) -> str:
    """Compute hex SHA-256 digest of a local file."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _parse_db_conn_params(db_url: str) -> tuple[list[str], dict[str, str], str]:
    """Parse db_url into CLI argument list, environment dictionary, and dbname."""
    url = make_url(db_url)
    args: list[str] = []
    env = os.environ.copy()

    dbname = url.database or "postgres"
    args.extend(["-d", dbname])

    if url.username:
        args.extend(["-U", url.username])
    if url.password:
        env["PGPASSWORD"] = url.password

    host: str | None = None
    if url.query and "host" in url.query:
        query_host = url.query["host"]
        host = query_host[0] if isinstance(query_host, tuple) else query_host
    elif url.host:
        host = url.host

    if host:
        args.extend(["-h", host])

    if url.port:
        args.extend(["-p", str(url.port)])

    return args, env, dbname


def _normalize_async_dsn(db_url: str) -> str:
    """Normalize database URL for asyncpg / SQLAlchemy async connection."""
    url = make_url(db_url)
    drivername = "postgresql+asyncpg"
    return url.set(drivername=drivername).render_as_string(hide_password=False)


async def _assert_backup_role_bypass_rls(conn: AsyncConnection) -> str:
    """Assert current_user has BYPASSRLS or SUPERUSER privilege for full-instance pg_dump."""
    role_row = (
        (
            await conn.execute(
                text(
                    "SELECT current_user::text AS role_name, "
                    "(SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user) "
                    "AS can_bypass;"
                )
            )
        )
        .mappings()
        .one()
    )
    role_name = str(role_row["role_name"])
    if not bool(role_row["can_bypass"]):
        msg = (
            f"Refusing full-instance backup as PostgreSQL role {role_name!r} without "
            "BYPASSRLS or SUPERUSER privilege (SEC-OPSIO-005): pg_dump --enable-row-security "
            "would silently dump 0 RLS-protected tenant rows. Configure "
            "KANBAN_BACKUP_DATABASE_URL or KANBAN_MIGRATOR_DATABASE_URL with a BYPASSRLS role."
        )
        raise BackupError(msg)
    return role_name


async def _count_live_workspaces(conn: AsyncConnection) -> int | None:
    """Return total rows in public.workspaces when the table exists, else None."""
    has_table = (
        await conn.execute(text("SELECT to_regclass('public.workspaces') IS NOT NULL;"))
    ).scalar()
    if not has_table:
        return None
    count = (await conn.execute(text("SELECT count(*) FROM public.workspaces;"))).scalar()
    return int(count or 0)


async def _inspect_db_metadata(
    db_url: str,
    *,
    tenant_state_out: dict[str, int | None] | None = None,
) -> tuple[str, str]:
    """Query PostgreSQL server version, role RLS bypass, tenant count, and Alembic revision."""
    async_dsn = _normalize_async_dsn(db_url)
    engine = create_async_engine(async_dsn)
    try:
        async with engine.connect() as conn:
            pg_ver_row = await conn.execute(text("SELECT version();"))
            pg_server_ver = str(pg_ver_row.scalar() or "unknown")

            await _assert_backup_role_bypass_rls(conn)
            ws_count = await _count_live_workspaces(conn)
            if tenant_state_out is not None:
                tenant_state_out["workspace_count"] = ws_count

            has_alembic = (
                await conn.execute(
                    text("SELECT to_regclass('public.alembic_version') IS NOT NULL;")
                )
            ).scalar()
            if has_alembic:
                alembic_row = await conn.execute(
                    text("SELECT version_num FROM alembic_version LIMIT 1;")
                )
                alembic_rev = str(alembic_row.scalar() or "none")
            else:
                alembic_rev = "none"

            return pg_server_ver, alembic_rev
    finally:
        await engine.dispose()


def _open_keyring_carryover_nofollow(keyring_path: Path) -> int | None:
    """Open keyring_path with O_NOFOLLOW; return None on ENOENT or raise BackupError."""
    try:
        is_sym = keyring_path.is_symlink()
    except OSError as err:
        if err.errno == errno.ENOENT:
            return None
        msg = f"Failed to read secrets carryover keyring at {keyring_path}: {err}"
        raise BackupError(msg) from err

    if is_sym:
        msg = (
            f"Failed to read secrets carryover keyring at {keyring_path}: "
            "path must not be a symlink"
        )
        raise BackupError(msg)

    read_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(str(keyring_path), read_flags)
    except OSError as err:
        if err.errno == errno.ENOENT:
            return None
        if err.errno == errno.ELOOP:
            msg = (
                f"Failed to read secrets carryover keyring at {keyring_path}: "
                "path must not be a symlink"
            )
            raise BackupError(msg) from err
        msg = f"Failed to read secrets carryover keyring at {keyring_path}: {err}"
        raise BackupError(msg) from err


def _load_keyring_secrets_strict(
    keyring_path: Path,
    master_kek_b64: str | None,
    pepper_b64: str | None,
) -> tuple[str | None, str | None]:
    """Read MASTER_KEK and KB_AUTH_PEPPER from keyring_path; fail closed unless ENOENT."""
    fd = _open_keyring_carryover_nofollow(keyring_path)
    if fd is None:
        return master_kek_b64, pepper_b64

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return master_kek_b64, pepper_b64
        chunks: list[bytes] = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as err:
        msg = f"Failed to read secrets carryover keyring at {keyring_path}: {err}"
        raise BackupError(msg) from err
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)

    if not isinstance(data, dict):
        msg = (
            f"Failed to read secrets carryover keyring at {keyring_path}: "
            "keyring JSON root must be an object"
        )
        raise BackupError(msg)

    master_kek_b64 = master_kek_b64 or (str(data["MASTER_KEK"]) if "MASTER_KEK" in data else None)
    pepper_b64 = pepper_b64 or (str(data["KB_AUTH_PEPPER"]) if "KB_AUTH_PEPPER" in data else None)
    return master_kek_b64, pepper_b64


def _is_permission_denied_path(target_path: Path) -> bool:
    """Return True when inspecting target_path fails with PermissionError (EACCES/EPERM)."""
    try:
        os.lstat(target_path)
    except PermissionError:
        return True
    except OSError:
        return False
    return False


def _read_validated_env_carryover() -> dict[str, str] | None:
    """Load and validate 32-byte MASTER_KEK and KB_AUTH_PEPPER from env, if both are set."""
    env_kek = os.environ.get("KB_MASTER_KEK_B64") or os.environ.get("KANBAN_MASTER_KEK")
    env_pepper = os.environ.get("KB_AUTH_PEPPER_B64") or os.environ.get("KANBAN_AUTH_PEPPER")
    if not env_kek or not env_pepper:
        return None
    return {
        "MASTER_KEK": _validate_b64url_32_secret(
            env_kek,
            "KB_MASTER_KEK_B64",
            source_label="environment",
            error_cls=BackupError,
        ),
        "KB_AUTH_PEPPER": _validate_b64url_32_secret(
            env_pepper,
            "KB_AUTH_PEPPER_B64",
            source_label="environment",
            error_cls=BackupError,
        ),
    }


def _read_secrets_carryover(
    keyring_path: Path | None,
) -> dict[str, str]:
    """Read and validate MASTER_KEK and KB_AUTH_PEPPER via load_key_material(); fail closed."""
    # CASCADING CONTRACT [STOR-06]: Preserve MASTER_KEK and KB_AUTH_PEPPER across backup/cutover.
    try:
        key_material = load_key_material(keyring_file=keyring_path)
    except (KeyMaterialError, OSError, ValueError) as err:
        env_keyring = os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
        blocked_path = (
            keyring_path
            if keyring_path is not None
            else (Path(env_keyring) if env_keyring is not None else None)
        )
        permission_blocked = isinstance(err.__cause__, PermissionError) or (
            blocked_path is not None and _is_permission_denied_path(blocked_path)
        )
        if permission_blocked or (keyring_path is None and env_keyring is None):
            env_secrets = _read_validated_env_carryover()
            if env_secrets is not None:
                return env_secrets
        target_desc = (
            str(keyring_path) if keyring_path is not None else "environment/default keyring"
        )
        msg = f"Failed to load secrets carryover keyring from {target_desc}: {err}"
        raise BackupError(msg) from err

    return {
        "MASTER_KEK": base64.urlsafe_b64encode(key_material.master_kek).decode("ascii").rstrip("="),
        "KB_AUTH_PEPPER": base64.urlsafe_b64encode(key_material.auth_pepper)
        .decode("ascii")
        .rstrip("="),
    }


def _write_fd_all(fd: int, payload: bytes | bytearray | memoryview) -> None:
    """Write all bytes of payload to an open file descriptor."""
    view = memoryview(payload)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


def _write_private_file_exclusive(target_path: Path, payload_bytes: bytes) -> None:
    """Create target_path atomically with mode 0600 via O_CREAT | O_EXCL | O_NOFOLLOW."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(target_path), flags, FILE_MODE_PRIVATE)
    try:
        os.fchmod(fd, FILE_MODE_PRIVATE)
        _write_fd_all(fd, payload_bytes)
    except Exception:
        with contextlib.suppress(OSError):
            target_path.unlink(missing_ok=True)
        raise
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _open_regular_read_nofollow(
    src_item: Path,
    *,
    error_cls: type[Exception],
    action: str,
) -> int:
    """Open src_item read-only with O_NOFOLLOW and verify S_ISREG via fstat."""
    if src_item.is_symlink():
        msg = f"Refusing to {action} symlinked attachment path: {src_item}"
        raise error_cls(msg)
    read_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        src_fd = os.open(str(src_item), read_flags)
    except OSError as err:
        if err.errno == errno.ELOOP:
            msg = f"Refusing to {action} symlinked attachment path: {src_item}"
            raise error_cls(msg) from err
        raise
    try:
        st = os.fstat(src_fd)
    except Exception:
        with contextlib.suppress(OSError):
            os.close(src_fd)
        raise
    if not stat.S_ISREG(st.st_mode):
        with contextlib.suppress(OSError):
            os.close(src_fd)
        msg = f"Refusing to {action} non-regular attachment path: {src_item}"
        raise error_cls(msg)
    return src_fd


def _assert_path_in_tree(
    candidate: Path,
    root_resolved: Path,
    *,
    error_cls: type[Exception],
    action: str,
    expect_dir: bool,
) -> None:
    """Verify candidate is a non-symlink file or dir strictly contained within root_resolved."""
    if candidate.is_symlink():
        msg = f"Refusing to {action} symlinked attachment path: {candidate}"
        raise error_cls(msg)
    try:
        st = os.lstat(candidate)
    except OSError as err:
        msg = f"Failed to inspect attachment path {candidate}: {err}"
        raise error_cls(msg) from err
    if stat.S_ISLNK(st.st_mode):
        msg = f"Refusing to {action} symlinked attachment path: {candidate}"
        raise error_cls(msg)
    if expect_dir and not stat.S_ISDIR(st.st_mode):
        msg = f"Refusing to {action} non-directory attachment path: {candidate}"
        raise error_cls(msg)
    if not expect_dir and not stat.S_ISREG(st.st_mode):
        msg = f"Refusing to {action} non-regular attachment path: {candidate}"
        raise error_cls(msg)
    if not candidate.resolve().is_relative_to(root_resolved):
        msg = f"Attachment path escapes root {root_resolved}: {candidate}"
        raise error_cls(msg)


def _iter_safe_tree_files(
    root_dir: Path,
    *,
    error_cls: type[Exception],
    action: str,
) -> Iterator[Path]:
    """Walk root_dir without following symlinks, yielding verified regular files."""
    root_resolved = root_dir.resolve()
    for root_str, dirnames, filenames in os.walk(root_dir, followlinks=False):
        dirnames.sort()
        root_path = Path(root_str)
        if root_path != root_dir:
            _assert_path_in_tree(
                root_path,
                root_resolved,
                error_cls=error_cls,
                action=action,
                expect_dir=True,
            )
        for dirname in dirnames:
            _assert_path_in_tree(
                root_path / dirname,
                root_resolved,
                error_cls=error_cls,
                action=action,
                expect_dir=True,
            )
        for name in sorted(filenames):
            item = root_path / name
            _assert_path_in_tree(
                item,
                root_resolved,
                error_cls=error_cls,
                action=action,
                expect_dir=False,
            )
            yield item


def _copy_and_hash_attachment_nofollow(src_item: Path, target: Path) -> str:
    """Copy src_item to target using O_NOFOLLOW and return its SHA-256 hex digest."""
    src_fd = _open_regular_read_nofollow(src_item, error_cls=BackupError, action="archive")
    hasher = hashlib.sha256()
    try:
        if target.is_symlink():
            msg = f"Refusing to archive into symlinked staging path: {target}"
            raise BackupError(msg)
        write_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        dst_fd = os.open(str(target), write_flags, FILE_MODE_PRIVATE)
        try:
            with contextlib.suppress(OSError):
                os.fchmod(dst_fd, FILE_MODE_PRIVATE)
            while chunk := os.read(src_fd, 65536):
                hasher.update(chunk)
                _write_fd_all(dst_fd, chunk)
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)
    return hasher.hexdigest()


def _index_attachments(attachments_dir: Path | None, work_dir: Path) -> tuple[str, int]:
    """Copy attachments into work directory without following symlinks and compute index SHA-256."""
    # CASCADING CONTRACT [STOR-02]: Archive nested sha256/... and icons/... blobs with SHA-256.
    if attachments_dir is None:
        return hashlib.sha256(b"{}").hexdigest(), 0
    if attachments_dir.is_symlink():
        msg = f"Refusing to archive symlinked attachment path: {attachments_dir}"
        raise BackupError(msg)
    if not attachments_dir.is_dir():
        empty_hash = hashlib.sha256(b"{}").hexdigest()
        return empty_hash, 0

    _validate_no_symlinks_in_tree(attachments_dir, error_cls=BackupError, action="archive")
    dest_dir = work_dir / "attachments"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    index: dict[str, str] = {}
    count = 0

    for item in _iter_safe_tree_files(attachments_dir, error_cls=BackupError, action="archive"):
        rel_name = item.relative_to(attachments_dir).as_posix()
        target = dest_dir / rel_name
        _ensure_real_parent_dirs(
            dest_dir,
            Path(rel_name),
            error_cls=BackupError,
            action="archive into",
            mode=DIR_MODE_PRIVATE,
        )
        if not target.resolve().is_relative_to(dest_root):
            msg = f"Staged attachment path escapes staging root {dest_dir}: {target}"
            raise BackupError(msg)
        index[rel_name] = _copy_and_hash_attachment_nofollow(item, target)
        count += 1

    index_json = json.dumps(index, sort_keys=True).encode("utf-8")
    index_sha256 = hashlib.sha256(index_json).hexdigest()
    return index_sha256, count


def _verify_extracted_attachments_index(extract_dir: Path, manifest: BackupManifest) -> None:
    """Verify extracted attachments directory matches manifest SHA-256 index and count."""
    if not manifest.sha256_attachments_index:
        return
    att_dir = extract_dir / "attachments"
    if att_dir.is_symlink():
        msg = f"Refusing to verify symlinked attachment path: {att_dir}"
        raise BackupIntegrityError(msg)
    if not att_dir.is_dir():
        if manifest.attachments_count > 0:
            msg = (
                "Archive missing attachments/ directory "
                f"(expected {manifest.attachments_count} files)"
            )
            raise BackupIntegrityError(msg)
        return

    _validate_no_symlinks_in_tree(att_dir, error_cls=BackupIntegrityError, action="verify")
    index: dict[str, str] = {}
    for item in _iter_safe_tree_files(att_dir, error_cls=BackupIntegrityError, action="verify"):
        rel_name = item.relative_to(att_dir).as_posix()
        index[rel_name] = _compute_file_sha256(item)

    if len(index) != manifest.attachments_count:
        msg = (
            f"Attachments count mismatch: actual {len(index)} != "
            f"expected {manifest.attachments_count}"
        )
        raise BackupIntegrityError(msg)

    actual_index_sha = hashlib.sha256(json.dumps(index, sort_keys=True).encode("utf-8")).hexdigest()
    if actual_index_sha != manifest.sha256_attachments_index:
        msg = (
            f"Attachments index SHA-256 mismatch: actual {actual_index_sha} != "
            f"expected {manifest.sha256_attachments_index}"
        )
        raise BackupIntegrityError(msg)


def _build_tar_archive(work_dir: Path, tar_out_path: Path) -> None:
    """Build deterministic uncompressed tar archive containing work_dir items."""
    tar_out_resolved = tar_out_path.resolve()

    def _exclude_self_filter(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
        candidate = (work_dir / tarinfo.name).resolve()
        if candidate == tar_out_resolved:
            return None
        return tarinfo

    with tarfile.open(tar_out_path, "w") as tar:
        for entry in sorted(work_dir.iterdir(), key=lambda p: p.name):
            if entry.resolve() == tar_out_resolved:
                continue
            tar.add(entry, arcname=entry.name, recursive=True, filter=_exclude_self_filter)


def _validate_tar_member_path(member: tarfile.TarInfo, dest_resolved: Path) -> Path:
    """Validate tar member name has no traversal, null byte, absolute prefix, or escape."""
    if not member.name or "\x00" in member.name:
        msg = f"Path traversal attempt detected in archive entry: {member.name!r}"
        raise BackupIntegrityError(msg)
    if (
        posixpath.isabs(member.name)
        or member.name.startswith(("/", "\\"))
        or ".." in PurePosixPath(member.name).parts
    ):
        msg = f"Path traversal attempt detected in archive entry: {member.name}"
        raise BackupIntegrityError(msg)

    raw_target = dest_resolved / member.name
    if raw_target.is_symlink():
        msg = f"Refusing to extract over symlinked path: {member.name}"
        raise BackupIntegrityError(msg)

    target_path = raw_target.resolve()
    if not target_path.is_relative_to(dest_resolved):
        msg = f"Path traversal attempt detected in archive entry: {member.name}"
        raise BackupIntegrityError(msg)
    if member.isreg() and target_path == dest_resolved:
        msg = f"Path traversal attempt detected in archive entry: {member.name}"
        raise BackupIntegrityError(msg)
    return target_path


def _validate_tar_member(member: tarfile.TarInfo, dest_resolved: Path) -> Path:
    """Validate a single tar member for containment, type allowlist, and size sanity."""
    target_path = _validate_tar_member_path(member, dest_resolved)

    if member.issym() or member.islnk() or member.isdev() or member.isfifo():
        msg = f"Forbidden tar member type in archive entry: {member.name}"
        raise BackupIntegrityError(msg)
    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
        msg = f"Unsupported non-regular tar member in archive entry: {member.name}"
        raise BackupIntegrityError(msg)
    if getattr(member, "sparse", None) is not None:
        msg = f"Forbidden sparse tar member in archive entry: {member.name}"
        raise BackupIntegrityError(msg)
    if member.size < 0:
        msg = f"Invalid negative size in archive entry: {member.name}"
        raise BackupIntegrityError(msg)

    try:
        tarfile.data_filter(member, str(dest_resolved))
    except tarfile.FilterError as err:
        msg = f"Unsafe tar member rejected by data filter ({member.name}): {err}"
        raise BackupIntegrityError(msg) from err

    return target_path


def _stream_tar_member_to_fd(
    src_stream: Any,  # noqa: ANN401 - tarfile.ExFileObject compatible stream
    out_fd: int,
    member: tarfile.TarInfo,
    actual_extracted_bytes: int,
) -> tuple[int, int]:
    """Copy tar member stream into out_fd while enforcing cumulative and declared limits."""
    member_bytes = 0
    with src_stream:
        while chunk := src_stream.read(65536):
            actual_extracted_bytes += len(chunk)
            member_bytes += len(chunk)
            if actual_extracted_bytes > MAX_BACKUP_TAR_EXTRACTED_BYTES:
                msg = (
                    "Archive extracted stream exceeds maximum byte limit "
                    f"({MAX_BACKUP_TAR_EXTRACTED_BYTES})"
                )
                raise BackupIntegrityError(msg)
            if member_bytes > member.size:
                msg = f"Archive member stream exceeds declared size for {member.name}"
                raise BackupIntegrityError(msg)
            _write_fd_all(out_fd, chunk)
    return actual_extracted_bytes, member_bytes


def _extract_tar_regular_member(
    tar: tarfile.TarFile,
    member: tarfile.TarInfo,
    target_path: Path,
    *,
    actual_extracted_bytes: int,
) -> int:
    """Stream-extract one regular tar member with O_NOFOLLOW and exact byte accounting."""
    src_stream = tar.extractfile(member)
    if src_stream is None:
        msg = f"Failed to read regular tar member stream: {member.name}"
        raise BackupIntegrityError(msg)

    if target_path.is_symlink():
        msg = f"Refusing to extract over symlinked path: {member.name}"
        raise BackupIntegrityError(msg)

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        out_fd = os.open(str(target_path), flags, FILE_MODE_PRIVATE)
    except OSError as err:
        msg = f"Failed to extract archive entry {member.name}: {err}"
        raise BackupIntegrityError(msg) from err

    try:
        with contextlib.suppress(OSError):
            os.fchmod(out_fd, FILE_MODE_PRIVATE)
        actual_extracted_bytes, member_bytes = _stream_tar_member_to_fd(
            src_stream,
            out_fd,
            member,
            actual_extracted_bytes,
        )
    except Exception:
        with contextlib.suppress(OSError):
            os.close(out_fd)
        with contextlib.suppress(OSError):
            target_path.unlink(missing_ok=True)
        raise
    else:
        os.close(out_fd)

    if member_bytes != member.size:
        with contextlib.suppress(OSError):
            target_path.unlink(missing_ok=True)
        msg = f"Archive member stream truncated for {member.name}"
        raise BackupIntegrityError(msg)

    return actual_extracted_bytes


def _safe_extract_tar(tar_path: Path, dest_dir: Path) -> None:
    """Extract tar archive ensuring zero path traversal, type safety, and size bounds."""
    dest_resolved = dest_dir.resolve()
    validated_members: list[tuple[tarfile.TarInfo, Path]] = []
    declared_bytes = 0

    try:
        with tarfile.open(tar_path, "r") as tar:
            member_count = 0
            while (member := tar.next()) is not None:
                member_count += 1
                if member_count > MAX_BACKUP_TAR_MEMBERS:
                    msg = f"Archive exceeds maximum member limit ({MAX_BACKUP_TAR_MEMBERS})"
                    raise BackupIntegrityError(msg)

                target_path = _validate_tar_member(member, dest_resolved)
                declared_bytes += member.size
                if declared_bytes > MAX_BACKUP_TAR_EXTRACTED_BYTES:
                    msg = (
                        "Archive exceeds maximum extracted byte limit "
                        f"({MAX_BACKUP_TAR_EXTRACTED_BYTES})"
                    )
                    raise BackupIntegrityError(msg)
                validated_members.append((member, target_path))

            actual_extracted_bytes = 0
            for member, target_path in validated_members:
                if member.isdir():
                    if target_path != dest_resolved:
                        _ensure_real_parent_dirs(
                            dest_resolved,
                            Path(member.name) / "placeholder",
                            error_cls=BackupIntegrityError,
                            action="extract into",
                            mode=DIR_MODE_PRIVATE,
                        )
                    continue

                _ensure_real_parent_dirs(
                    dest_resolved,
                    Path(member.name),
                    error_cls=BackupIntegrityError,
                    action="extract into",
                    mode=DIR_MODE_PRIVATE,
                )
                actual_extracted_bytes = _extract_tar_regular_member(
                    tar,
                    member,
                    target_path,
                    actual_extracted_bytes=actual_extracted_bytes,
                )
    except tarfile.TarError as err:
        msg = f"Corrupt or invalid tar archive: {err}"
        raise BackupIntegrityError(msg) from err


def _execute_pg_dump(pg_dump_bin: str, db_url: str, pgdump_file: Path) -> str:
    """Execute pg_dump subprocess and return computed SHA-256 digest."""
    conn_args, env, _ = _parse_db_conn_params(db_url)
    dump_cmd = [
        pg_dump_bin,
        "--format=custom",
        "--no-owner",
        "--enable-row-security",
        "-f",
        str(pgdump_file),
        *conn_args,
    ]
    try:
        subprocess.run(  # noqa: S603 - zero-shell subprocess invocation with validated arguments
            dump_cmd,
            env=env,
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as err:
        stderr_msg = err.stderr.decode("utf-8", errors="replace")
        msg = f"pg_dump execution failed (exit code {err.returncode}): {stderr_msg}"
        raise BackupError(msg) from err
    except FileNotFoundError as err:
        msg = f"pg_dump executable not found at {pg_dump_bin}"
        raise BackupError(msg) from err
    except OSError as err:
        msg = f"pg_dump executable failed to launch at {pg_dump_bin}: {err}"
        raise BackupError(msg) from err

    return _compute_file_sha256(pgdump_file)


def _atomic_write_encrypted_tar(
    tar_path: Path,
    out_path: Path,
    key_source: KeySource,
) -> int:
    """Atomically encrypt tar archive to destination with mode 0600."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rand_token = os.urandom(8).hex()
    tmp_archive = out_path.with_name(f".{out_path.name}.{rand_token}.tmp")

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp_archive), flags, FILE_MODE_PRIVATE)

    try:
        with (
            os.fdopen(fd, "wb", closefd=True) as out_f,
            tar_path.open("rb") as tar_f,
        ):
            plain_bytes = encrypt_stream(tar_f, out_f, key_source)
            out_f.flush()
            os.fsync(out_f.fileno())
    except Exception:
        with contextlib.suppress(OSError):
            tmp_archive.unlink(missing_ok=True)
        raise

    tmp_archive.replace(out_path)
    return plain_bytes


def _run_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run an async coroutine synchronously, safely handling running event loops."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is None:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(asyncio.run, coro)
        return future.result()


def _count_dumped_workspaces_sql(sql_text: str) -> int:
    """Count public.workspaces rows inside pg_restore SQL output."""
    in_copy = False
    rows = 0
    for line in sql_text.splitlines():
        if not in_copy:
            if _WORKSPACES_COPY_RE.match(line):
                in_copy = True
            continue
        if line == r"\.":
            return rows
        rows += 1
    if in_copy:
        msg = "Truncated COPY block while verifying workspaces in pg_dump archive"
        raise BackupError(msg)
    return rows


def _count_dumped_workspaces(pgdump_file: Path) -> int:
    """Extract public.workspaces COPY stream via pg_restore and count dumped rows."""
    if not pgdump_file.is_file() or pgdump_file.stat().st_size == 0:
        msg = f"pg_dump produced missing or empty dump file: {pgdump_file}"
        raise BackupError(msg)

    pg_restore_bin = resolve_pg_restore_bin()
    cmd = [
        pg_restore_bin,
        "--data-only",
        "--schema=public",
        "--table=workspaces",
        "-f",
        "-",
        str(pgdump_file),
    ]
    try:
        proc = subprocess.run(  # noqa: S603 - zero-shell subprocess invocation with validated arguments
            cmd,
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as err:
        stderr_msg = err.stderr.decode("utf-8", errors="replace")
        msg = (
            "Failed to verify dumped workspace rows via pg_restore "
            f"(exit code {err.returncode}): {stderr_msg}"
        )
        raise BackupError(msg) from err
    except FileNotFoundError as err:
        msg = f"pg_restore executable not found at {pg_restore_bin}"
        raise BackupError(msg) from err
    except OSError as err:
        msg = f"pg_restore executable failed to launch at {pg_restore_bin}: {err}"
        raise BackupError(msg) from err

    return _count_dumped_workspaces_sql(proc.stdout.decode("utf-8", errors="replace"))


def _verify_dumped_workspace_parity(
    pgdump_file: Path,
    live_workspace_count: int | None,
) -> int | None:
    """Verify dumped workspaces row count matches non-empty live database state."""
    if live_workspace_count is None:
        return None
    if live_workspace_count == 0:
        return 0
    dumped_count = _count_dumped_workspaces(pgdump_file)
    if dumped_count == 0 or dumped_count < live_workspace_count:
        msg = (
            f"Backup tenant row parity check failed (SEC-OPSIO-005): live database has "
            f"{live_workspace_count} workspace(s), but pg_dump archive contains "
            f"{dumped_count}. Refusing to write incomplete backup archive."
        )
        raise BackupError(msg)
    return dumped_count


def create_backup(  # noqa: PLR0913 - Ticket specification mandates 6 parameters
    db_url: str,
    out_path: Path,
    key_source: KeySource,
    *,
    include_secrets: bool = False,
    keyring_path: Path | None = None,
    attachments_dir: Path | None = None,
) -> BackupSummary:
    """Create an encrypted backup archive atomically with permissions 0600."""
    start_time = time.monotonic()
    carryover_secrets = _read_secrets_carryover(keyring_path) if include_secrets else None
    tenant_state: dict[str, int | None] = {}
    pg_server_ver, alembic_rev = _run_sync(
        _inspect_db_metadata(db_url, tenant_state_out=tenant_state)
    )
    live_workspace_count = tenant_state.get("workspace_count")
    pg_dump_bin = resolve_pg_dump_bin()

    with tempfile.TemporaryDirectory(prefix="kb_backup_work_") as tmp_stage_str:
        stage_dir = Path(tmp_stage_str)
        stage_dir.chmod(DIR_MODE_PRIVATE)
        work_dir = stage_dir / "work"
        work_dir.mkdir(mode=DIR_MODE_PRIVATE)

        pgdump_file = work_dir / "database.pgdump"
        sha256_pgdump = _execute_pg_dump(pg_dump_bin, db_url, pgdump_file)
        verified_workspaces_count = _verify_dumped_workspace_parity(
            pgdump_file, live_workspace_count
        )
        att_sha256, att_count = _index_attachments(attachments_dir, work_dir)

        if carryover_secrets is not None:
            secrets_path = work_dir / "secrets_carryover.json"
            _write_private_file_exclusive(
                secrets_path,
                json.dumps(carryover_secrets, indent=2).encode("utf-8"),
            )

        manifest = BackupManifest(
            format_version=MANIFEST_FORMAT_VERSION,
            created_at=datetime.now(UTC).isoformat(),
            alembic_revision=alembic_rev,
            pg_server_version=pg_server_ver,
            sha256_pgdump=sha256_pgdump,
            sha256_attachments_index=att_sha256,
            includes_keyring_secrets=include_secrets,
            attachments_count=att_count,
            workspaces_count=verified_workspaces_count,
        )

        manifest_path = work_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest.to_dict(), indent=2), encoding="utf-8")

        tar_path = stage_dir / "archive.tar"
        _build_tar_archive(work_dir, tar_path)
        plain_bytes = _atomic_write_encrypted_tar(tar_path, out_path, key_source)

    size_bytes = out_path.stat().st_size
    duration = time.monotonic() - start_time

    return BackupSummary(
        archive_path=out_path,
        manifest=manifest,
        size_bytes=size_bytes,
        plain_bytes=plain_bytes,
        duration_seconds=duration,
    )


def verify_backup(archive_path: Path, key_source: KeySource) -> BackupManifest:
    """Verify archive cryptographic integrity, framing, and pgdump checksum.

    Executes without touching PostgreSQL. Raises BackupIntegrityError on any failure.
    """
    if not archive_path.is_file():
        msg = f"Backup archive does not exist: {archive_path}"
        raise BackupIntegrityError(msg)

    with tempfile.TemporaryDirectory(prefix="kb_verify_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        tmp_dir.chmod(DIR_MODE_PRIVATE)

        tar_path = tmp_dir / "decrypted.tar"
        with (
            archive_path.open("rb") as in_f,
            tar_path.open("wb") as out_f,
        ):
            decrypt_stream(in_f, out_f, key_source)

        extract_dir = tmp_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        _safe_extract_tar(tar_path, extract_dir)

        manifest_file = extract_dir / "manifest.json"
        if not manifest_file.is_file():
            msg = "Archive manifest.json is missing"
            raise BackupIntegrityError(msg)

        try:
            manifest_dict = json.loads(manifest_file.read_text(encoding="utf-8"))
            manifest = BackupManifest.from_dict(manifest_dict)
        except (OSError, json.JSONDecodeError, KeyError, ValueError) as err:
            msg = f"Archive manifest.json is invalid: {err}"
            raise BackupIntegrityError(msg) from err

        pgdump_file = extract_dir / "database.pgdump"
        if not pgdump_file.is_file():
            msg = "Archive database.pgdump is missing"
            raise BackupIntegrityError(msg)

        actual_sha256 = _compute_file_sha256(pgdump_file)
        if actual_sha256 != manifest.sha256_pgdump:
            msg = (
                f"database.pgdump SHA-256 mismatch: "
                f"actual {actual_sha256} != expected {manifest.sha256_pgdump}"
            )
            raise BackupIntegrityError(msg)

        _verify_extracted_attachments_index(extract_dir, manifest)
        return manifest


async def _assert_target_db_empty_or_confirmed(
    db_url: str,
    *,
    confirm_overwrite: bool,
) -> None:
    """Ensure target database has zero tenant tables or confirm_overwrite is set."""
    async_dsn = _normalize_async_dsn(db_url)
    engine = create_async_engine(async_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            check_sql = (
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                "AND table_name NOT IN ('spatial_ref_sys');"
            )
            count = (await conn.execute(text(check_sql))).scalar() or 0
            if count > 0 and not confirm_overwrite:
                msg = (
                    f"Target database is not empty ({count} tables found in public schema). "
                    "Refusing restore unless confirm_overwrite=True (--confirm-overwrite) is set."
                )
                raise TargetDatabaseNotEmptyError(msg)

            if count > 0 and confirm_overwrite:
                try:
                    await conn.execute(text("DROP SCHEMA public CASCADE;"))
                    await conn.execute(text("CREATE SCHEMA IF NOT EXISTS public;"))
                    await conn.execute(text("CREATE SCHEMA IF NOT EXISTS kb_auth;"))
                    await conn.execute(text("CREATE SCHEMA IF NOT EXISTS kb_infra;"))
                    await conn.execute(text("REVOKE CREATE ON SCHEMA public FROM PUBLIC;"))
                    await conn.execute(
                        text("GRANT USAGE ON SCHEMA public TO kanban_app, app_rls_reader;")
                    )
                except Exception as drop_err:  # noqa: BLE001
                    logger.warning(
                        "Could not drop public schema cleanly (%s); relying on pg_restore --clean",
                        drop_err,
                    )
                with contextlib.suppress(Exception):
                    await conn.execute(
                        text("GRANT USAGE ON SCHEMA kb_auth TO kanban_app, app_rls_reader;")
                    )
                with contextlib.suppress(Exception):
                    await conn.execute(
                        text("GRANT USAGE ON SCHEMA kb_infra TO kanban_migrator, kanban_app;")
                    )
    finally:
        await engine.dispose()


async def _verify_post_restore_invariants(
    db_url: str,
    manifest: BackupManifest,
) -> tuple[int, int]:
    """Execute post-restore verification: roles, alembic, activity chain, links, RLS."""
    async_dsn = _normalize_async_dsn(db_url)
    engine = create_async_engine(async_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            # 1. Re-apply extensions and schema privileges
            for ext in ("pgcrypto", "ltree", "pg_trgm", "btree_gist", "vector"):
                with contextlib.suppress(Exception):
                    await conn.execute(text(f"CREATE EXTENSION IF NOT EXISTS {ext};"))

            await conn.execute(text("REVOKE CREATE ON SCHEMA public FROM PUBLIC;"))
            await conn.execute(text("GRANT USAGE ON SCHEMA public TO kanban_app, app_rls_reader;"))
            with contextlib.suppress(Exception):
                await conn.execute(
                    text("GRANT USAGE ON SCHEMA kb_auth TO kanban_app, app_rls_reader;")
                )
            with contextlib.suppress(Exception):
                await conn.execute(
                    text("GRANT USAGE ON SCHEMA kb_infra TO kanban_migrator, kanban_app;")
                )
            with contextlib.suppress(Exception):
                await conn.execute(
                    text("GRANT SELECT ON TABLE alembic_version TO kanban_app, app_rls_reader;")
                )

            # Enforce NOBYPASSRLS fail-closed
            await conn.execute(text("ALTER ROLE kanban_app NOBYPASSRLS;"))
            await conn.execute(text("ALTER ROLE app_rls_reader NOBYPASSRLS;"))

            # 2. Verify Alembic current revision matches manifest
            if manifest.alembic_revision and manifest.alembic_revision not in ("none", "head"):
                alembic_row = await conn.execute(
                    text("SELECT version_num FROM alembic_version LIMIT 1;")
                )
                current_rev = str(alembic_row.scalar() or "")
                if current_rev != manifest.alembic_revision:
                    msg = (
                        f"Post-restore Alembic revision mismatch: "
                        f"{current_rev} != {manifest.alembic_revision}"
                    )
                    raise RestoreVerificationError(msg)

            # 3. Verify activity chain across every workspace
            workspaces_res = await conn.execute(text("SELECT id FROM workspaces;"))
            workspaces = workspaces_res.scalars().all()
            workspaces_checked = 0

            for ws_id in workspaces:
                chain_res = await conn.execute(
                    text("SELECT is_valid, failure_reason FROM verify_activity_chain(:ws_id);"),
                    {"ws_id": ws_id},
                )
                row = chain_res.mappings().one()
                if not row["is_valid"]:
                    msg = (
                        f"Activity chain verification failed on workspace {ws_id}: "
                        f"{row['failure_reason']}"
                    )
                    raise RestoreVerificationError(msg)
                workspaces_checked += 1

            # 4. Audit object links asserting 0 newly broken links
            links_audited = 0
            for ws_id in workspaces:
                audit_res = await conn.execute(
                    text("SELECT count(*) FROM audit_object_links(:ws_id);"),
                    {"ws_id": ws_id},
                )
                broken_count = audit_res.scalar() or 0
                if broken_count > 0:
                    msg = (
                        f"audit_object_links discovered {broken_count} broken links "
                        f"in workspace {ws_id}"
                    )
                    raise RestoreVerificationError(msg)
                links_audited += 1

            # 5. Assert FORCE ROW LEVEL SECURITY on all tenant tables
            rls_sql = (
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
                "FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
                "AND c.relname NOT IN ('alembic_version', 'link_type_matrix', 'spatial_ref_sys');"
            )
            rls_rows = (await conn.execute(text(rls_sql))).fetchall()
            for r in rls_rows:
                relname, rls_active, force_rls = r[0], r[1], r[2]
                if not rls_active or not force_rls:
                    msg = (
                        f"FORCE ROW LEVEL SECURITY is inactive on table {relname}: "
                        f"relrowsecurity={rls_active}, relforcerowsecurity={force_rls}"
                    )
                    raise RestoreVerificationError(msg)

            return workspaces_checked, links_audited
    finally:
        await engine.dispose()


def _read_existing_db_roles(target_keyring_path: Path) -> tuple[str, str]:
    """Read preserved db_roles passwords from existing non-symlink keyring or generate fresh."""
    app_pw = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    mig_pw = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    if target_keyring_path.is_symlink() or not target_keyring_path.is_file():
        return app_pw, mig_pw
    with contextlib.suppress(OSError, json.JSONDecodeError):
        existing_fd = os.open(
            str(target_keyring_path),
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        )
        with os.fdopen(existing_fd, "r", encoding="utf-8") as existing_f:
            existing = json.load(existing_f)
        if isinstance(existing, dict) and isinstance(existing.get("db_roles"), dict):
            db_roles_existing = existing["db_roles"]
            app_pw = str(db_roles_existing.get("kanban_app") or app_pw)
            mig_pw = str(db_roles_existing.get("kanban_migrator") or mig_pw)
    return app_pw, mig_pw


def _write_keyring_atomic(target_keyring_path: Path, payload_bytes: bytes) -> None:
    """Atomically write keyring JSON using O_CREAT | O_EXCL | O_NOFOLLOW and mode 0600."""
    tmp_keyring = target_keyring_path.with_name(
        f".{target_keyring_path.name}.{os.getpid()}.{os.urandom(8).hex()}.tmp"
    )
    _write_private_file_exclusive(tmp_keyring, payload_bytes)
    if target_keyring_path.is_symlink():
        with contextlib.suppress(OSError):
            tmp_keyring.unlink(missing_ok=True)
        msg = f"Refusing to restore keyring into symlinked path: {target_keyring_path}"
        raise RestoreError(msg)
    try:
        tmp_keyring.replace(target_keyring_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_keyring.unlink(missing_ok=True)
        raise


def _validate_b64url_32_secret(
    raw_val: object,
    key_name: str,
    *,
    source_label: str,
    error_cls: type[BackupError],
) -> str:
    """Validate that a secret value is a non-empty base64url-encoded 32-byte key."""
    if not isinstance(raw_val, str) or not raw_val or raw_val.strip() != raw_val:
        msg = f"Invalid or missing {key_name} in {source_label}"
        raise error_cls(msg)
    padding = "=" * (-len(raw_val) % 4)
    try:
        decoded = base64.b64decode(raw_val + padding, altchars=b"-_", validate=True)
    except Exception as err:
        msg = f"Malformed base64url {key_name} in {source_label}: {err}"
        raise error_cls(msg) from err
    if len(decoded) != KEY_LENGTH_BYTES:
        msg = (
            f"Invalid {key_name} length in {source_label}: "
            f"expected {KEY_LENGTH_BYTES} bytes, got {len(decoded)}"
        )
        raise error_cls(msg)
    return base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")


def _validate_carryover_b64_key(data: dict[str, Any], key_name: str) -> str:
    """Validate that a carryover key is a non-empty base64url-encoded 32-byte secret."""
    return _validate_b64url_32_secret(
        data.get(key_name),
        key_name,
        source_label="secrets_carryover.json",
        error_cls=RestoreError,
    )


def _open_carryover_fd(secrets_file: Path) -> int | None:
    """Open secrets_carryover.json with O_NOFOLLOW, returning None on ENOENT."""
    if secrets_file.is_symlink():
        msg = f"Refusing to restore secrets from symlinked carryover file: {secrets_file}"
        raise RestoreError(msg)

    read_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(str(secrets_file), read_flags)
    except OSError as err:
        if err.errno == errno.ENOENT:
            return None
        if err.errno == errno.ELOOP:
            msg = f"Refusing to restore secrets from symlinked carryover file: {secrets_file}"
            raise RestoreError(msg) from err
        msg = f"Failed to open secrets_carryover.json: {err}"
        raise RestoreError(msg) from err


def _read_carryover_bytes_from_fd(fd: int, secrets_file: Path) -> bytes:
    """Validate regular file stat and read bounded carryover bytes from fd."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        msg = f"secrets_carryover.json must be a regular file: {secrets_file}"
        raise RestoreError(msg)
    if st.st_size > MAX_CARRYOVER_FILE_BYTES:
        msg = "secrets_carryover.json exceeds maximum allowed size"
        raise RestoreError(msg)
    chunks: list[bytes] = []
    total = 0
    while chunk := os.read(fd, MAX_CARRYOVER_FILE_BYTES):
        total += len(chunk)
        if total > MAX_CARRYOVER_FILE_BYTES:
            msg = "secrets_carryover.json exceeds maximum allowed size"
            raise RestoreError(msg)
        chunks.append(chunk)
    return b"".join(chunks)


def _read_carryover_secrets_file(secrets_file: Path) -> tuple[str, str] | None:
    """Read and validate secrets_carryover.json; return None if absent or raise RestoreError."""
    fd = _open_carryover_fd(secrets_file)
    if fd is None:
        return None

    try:
        raw_bytes = _read_carryover_bytes_from_fd(fd, secrets_file)
        secrets_data = json.loads(raw_bytes.decode("utf-8"))
    except RestoreError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        msg = f"Failed to parse secrets_carryover.json: {err}"
        raise RestoreError(msg) from err
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)

    if not isinstance(secrets_data, dict):
        msg = "secrets_carryover.json root must be a JSON object"
        raise RestoreError(msg)

    validated_kek = _validate_carryover_b64_key(secrets_data, "MASTER_KEK")
    validated_pepper = _validate_carryover_b64_key(secrets_data, "KB_AUTH_PEPPER")
    return validated_kek, validated_pepper


def _restore_secrets(
    extract_dir: Path,
    target_keyring_path: Path | None,
) -> bool:
    """Extract and carry over validated keyring secrets if present in archive."""
    if target_keyring_path is None:
        return False

    if target_keyring_path.is_symlink() or target_keyring_path.parent.is_symlink():
        msg = f"Refusing to restore keyring into symlinked path: {target_keyring_path}"
        raise RestoreError(msg)

    secrets_file = extract_dir / "secrets_carryover.json"
    validated = _read_carryover_secrets_file(secrets_file)
    if validated is None:
        return False

    validated_kek, validated_pepper = validated

    try:
        target_keyring_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            target_keyring_path.parent.chmod(DIR_MODE_PRIVATE)
        session_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
        app_pw, mig_pw = _read_existing_db_roles(target_keyring_path)
        target_payload = {
            "version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "MASTER_KEK": validated_kek,
            "KB_AUTH_PEPPER": validated_pepper,
            "SESSION_HMAC_KEY": session_key,
            "db_roles": {"kanban_app": app_pw, "kanban_migrator": mig_pw},
        }
        _write_keyring_atomic(
            target_keyring_path,
            json.dumps(target_payload, indent=2).encode("utf-8"),
        )
    except RestoreError:
        raise
    except (OSError, ValueError) as err:
        msg = f"Failed to restore secrets carryover into {target_keyring_path}: {err}"
        raise RestoreError(msg) from err
    else:
        return True


def _validate_no_symlinks_in_tree(
    dest_dir: Path,
    *,
    error_cls: type[Exception] = RestoreError,
    action: str = "restore into",
) -> None:
    """Reject symlinks at dest_dir or anywhere inside its existing directory tree."""
    if dest_dir.is_symlink():
        msg = f"Refusing to {action} symlinked attachment path: {dest_dir}"
        raise error_cls(msg)
    dest_resolved = dest_dir.resolve()
    for root_str, dirnames, filenames in os.walk(dest_dir, followlinks=False):
        root_path = Path(root_str)
        if root_path.is_symlink():
            msg = f"Refusing to {action} symlinked attachment path: {root_path}"
            raise error_cls(msg)
        for name in (*dirnames, *filenames):
            candidate = root_path / name
            if candidate.is_symlink():
                msg = f"Refusing to {action} symlinked attachment path: {candidate}"
                raise error_cls(msg)
            try:
                st = os.lstat(candidate)
            except OSError as err:
                msg = f"Failed to inspect attachment path {candidate}: {err}"
                raise error_cls(msg) from err
            if stat.S_ISLNK(st.st_mode):
                msg = f"Refusing to {action} symlinked attachment path: {candidate}"
                raise error_cls(msg)
            if not candidate.resolve().is_relative_to(dest_resolved):
                msg = f"Attachment path escapes root {dest_dir}: {candidate}"
                raise error_cls(msg)


def _ensure_real_parent_dirs(
    root_dir: Path,
    rel: Path,
    *,
    error_cls: type[Exception] = RestoreError,
    action: str = "restore into",
    mode: int = 0o750,
) -> None:
    """Ensure every parent component between root_dir and target is a real directory."""
    cur = root_dir
    for part in rel.parts[:-1]:
        cur = cur / part
        if cur.is_symlink():
            msg = f"Refusing to {action} symlinked attachment path: {cur}"
            raise error_cls(msg)
        if not cur.exists():
            cur.mkdir(mode=mode)
        elif not cur.is_dir():
            msg = f"Refusing to {action} non-directory attachment path: {cur}"
            raise error_cls(msg)


def _ensure_real_attachment_parent_dirs(dest_dir: Path, rel: Path) -> None:
    """Ensure every parent component between dest_dir and target is a real directory."""
    _ensure_real_parent_dirs(
        dest_dir,
        rel,
        error_cls=RestoreError,
        action="restore into",
        mode=0o750,
    )


def _copy_attachment_nofollow(src_item: Path, target: Path) -> None:
    """Write attachment file to target using O_NOFOLLOW without following symlinks."""
    src_fd = _open_regular_read_nofollow(src_item, error_cls=RestoreError, action="restore from")
    try:
        if target.is_symlink():
            msg = f"Refusing to restore into symlinked attachment path: {target}"
            raise RestoreError(msg)
        write_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(target), write_flags, 0o600)
        except OSError as err:
            if err.errno == errno.ELOOP:
                msg = f"Refusing to restore into symlinked attachment path: {target}"
                raise RestoreError(msg) from err
            raise
        try:
            with contextlib.suppress(OSError):
                os.fchmod(fd, 0o600)
            while chunk := os.read(src_fd, 65536):
                _write_fd_all(fd, chunk)
        finally:
            os.close(fd)
    finally:
        os.close(src_fd)


def _restore_attachments(extract_dir: Path, dest_dir: Path | None) -> int:
    """Restore attachments to destination directory without following symlinks."""
    if dest_dir is None:
        return 0
    att_source = extract_dir / "attachments"
    if att_source.is_symlink():
        msg = f"Refusing to restore from symlinked attachment path: {att_source}"
        raise RestoreError(msg)
    if not att_source.exists():
        return 0
    if not att_source.is_dir():
        msg = f"Refusing to restore from non-directory attachment path: {att_source}"
        raise RestoreError(msg)

    _validate_no_symlinks_in_tree(att_source, error_cls=RestoreError, action="restore from")

    if dest_dir.is_symlink():
        msg = f"Refusing to restore into symlinked attachment path: {dest_dir}"
        raise RestoreError(msg)
    if dest_dir.exists() and not dest_dir.is_dir():
        msg = f"Refusing to restore into non-directory attachment path: {dest_dir}"
        raise RestoreError(msg)
    dest_dir.mkdir(parents=True, exist_ok=True)
    _validate_no_symlinks_in_tree(dest_dir, error_cls=RestoreError, action="restore into")

    dest_resolved = dest_dir.resolve()
    count = 0
    for item in _iter_safe_tree_files(att_source, error_cls=RestoreError, action="restore from"):
        rel = item.relative_to(att_source)
        _ensure_real_attachment_parent_dirs(dest_dir, rel)
        target = dest_dir / rel
        if not target.resolve().is_relative_to(dest_resolved):
            msg = f"Restored attachment path escapes destination {dest_dir}: {target}"
            raise RestoreError(msg)
        _copy_attachment_nofollow(item, target)
        count += 1
    return count


def _execute_pg_restore(pg_restore_bin: str, target_db_url: str, pgdump_file: Path) -> None:
    """Execute pg_restore subprocess against target database."""
    conn_args, env, _ = _parse_db_conn_params(target_db_url)
    restore_cmd = [
        pg_restore_bin,
        "--clean",
        "--if-exists",
        "--no-owner",
        "--exit-on-error",
        *conn_args,
        str(pgdump_file),
    ]

    try:
        subprocess.run(  # noqa: S603 - zero-shell subprocess invocation with validated arguments
            restore_cmd,
            env=env,
            check=True,
            capture_output=True,
        )
    except FileNotFoundError as err:
        msg = f"pg_restore executable not found at {pg_restore_bin}"
        raise RestoreError(msg) from err
    except OSError as err:
        msg = f"pg_restore executable failed to launch at {pg_restore_bin}: {err}"
        raise RestoreError(msg) from err
    except subprocess.CalledProcessError as err:
        stderr_msg = err.stderr.decode("utf-8", errors="replace")
        msg = f"pg_restore execution failed (exit code {err.returncode}): {stderr_msg}"
        raise RestoreError(msg) from err


def _unpack_archive_for_restore(
    archive_path: Path,
    key_source: KeySource,
    tmp_dir: Path,
) -> tuple[Path, BackupManifest]:
    """Decrypt archive and extract tar into temporary directory."""
    with archive_path.open("rb") as f:
        header_peek = f.read(4)

    if header_peek == b"KBKP":
        payload = archive_path.read_bytes()
        passphrase_val = getattr(key_source, "_passphrase", None)
        passphrase_str: str | None
        if isinstance(passphrase_val, bytes):
            passphrase_str = passphrase_val.decode("utf-8", errors="replace")
        elif isinstance(passphrase_val, str):
            passphrase_str = passphrase_val
        else:
            passphrase_str = None
        master_kek = (
            getattr(key_source, "_key", None)
            if hasattr(key_source, "_key")
            else getattr(key_source, "master_kek", None)
        )
        plain_dump = decrypt_backup(payload, passphrase=passphrase_str, master_kek=master_kek)
        extract_dir = tmp_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        pgdump_file = extract_dir / "database.pgdump"
        pgdump_file.write_bytes(plain_dump)
        actual_sha256 = _compute_file_sha256(pgdump_file)
        manifest = BackupManifest(
            format_version=MANIFEST_FORMAT_VERSION,
            created_at=datetime.now(UTC).isoformat(),
            alembic_revision="head",
            pg_server_version="PostgreSQL 16",
            sha256_pgdump=actual_sha256,
            sha256_attachments_index="",
            includes_keyring_secrets=False,
            attachments_count=0,
        )
        return extract_dir, manifest

    tar_path = tmp_dir / "decrypted.tar"
    with (
        archive_path.open("rb") as in_f,
        tar_path.open("wb") as out_f,
    ):
        decrypt_stream(in_f, out_f, key_source)

    extract_dir = tmp_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    _safe_extract_tar(tar_path, extract_dir)

    manifest_file = extract_dir / "manifest.json"
    manifest_dict = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest = BackupManifest.from_dict(manifest_dict)

    pgdump_file = extract_dir / "database.pgdump"
    actual_sha256 = _compute_file_sha256(pgdump_file)
    if actual_sha256 != manifest.sha256_pgdump:
        msg = (
            f"database.pgdump SHA-256 verification failed during restore: "
            f"{actual_sha256} != {manifest.sha256_pgdump}"
        )
        raise BackupIntegrityError(msg)

    _verify_extracted_attachments_index(extract_dir, manifest)
    return extract_dir, manifest


def restore_backup(  # noqa: PLR0913 - Ticket specification mandates 6 parameters
    archive_path: Path,
    target_db_url: str,
    key_source: KeySource,
    *,
    confirm_overwrite: bool = False,
    target_keyring_path: Path | None = None,
    restore_attachments_dir: Path | None = None,
) -> RestoreReport:
    """Restore database from encrypted backup archive with full verification."""
    start_time = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="kb_restore_work_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        tmp_dir.chmod(DIR_MODE_PRIVATE)

        # 1. Unpack, decrypt, and verify archive integrity FIRST before touching target DB
        extract_dir, manifest = _unpack_archive_for_restore(archive_path, key_source, tmp_dir)

        # 2. Refuse restore if database is non-empty and confirm_overwrite is False
        _run_sync(
            _assert_target_db_empty_or_confirmed(
                target_db_url,
                confirm_overwrite=confirm_overwrite,
            )
        )

        pg_restore_bin = resolve_pg_restore_bin()
        pgdump_file = extract_dir / "database.pgdump"

        _execute_pg_restore(pg_restore_bin, target_db_url, pgdump_file)

        ws_checked, links_audited = _run_sync(
            _verify_post_restore_invariants(target_db_url, manifest)
        )

        secrets_restored = _restore_secrets(extract_dir, target_keyring_path)
        att_restored = _restore_attachments(extract_dir, restore_attachments_dir)

    duration = time.monotonic() - start_time
    return RestoreReport(
        archive_path=archive_path,
        target_db_url=target_db_url,
        manifest=manifest,
        workspaces_verified=ws_checked,
        links_audited=links_audited,
        secrets_restored=secrets_restored,
        attachments_restored=att_restored,
        duration_seconds=duration,
    )
