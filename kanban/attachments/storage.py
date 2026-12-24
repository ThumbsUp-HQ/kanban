"""Local filesystem blob store with content-addressed SHA-256 storage (S5.4)."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.ext.asyncio import AsyncSession

# CASCADING CONTRACT [URI-01]: Content-addressed SHA-256 storage key format; must match
# PostgreSQL CHECK constraints in attachments, workspaces, and projects.
STORAGE_KEY_REGEX = re.compile(r"^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$")


class BlobStorageError(ValueError):
    """Raised when blob storage operations fail or paths are invalid."""


def compute_storage_key(data: bytes) -> tuple[str, bytes]:
    """Compute canonical URI-01 storage key and raw SHA-256 digest for blob bytes."""
    raw_sha = hashlib.sha256(data).digest()
    h = raw_sha.hex()
    # CASCADING CONTRACT [URI-01]: Two-level hex fan-out storage key persisted in DB rows.
    return f"sha256/{h[:2]}/{h[2:4]}/{h}", raw_sha


def _validate_storage_key(storage_key: str) -> None:
    """Validate storage key format against URI-01 before locking or path resolution."""
    if not STORAGE_KEY_REGEX.match(storage_key):
        msg = f"Invalid storage key format: {storage_key!r}"
        raise BlobStorageError(msg)


async def acquire_cas_storage_key_lock(session: AsyncSession, storage_key: str) -> None:
    """Acquire transaction-scoped advisory lock matching app_filter_unreferenced_storage_keys."""
    _validate_storage_key(storage_key)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('cas:' || :key, 0))"),
        {"key": storage_key},
    )


async def acquire_cas_storage_key_locks(
    session: AsyncSession,
    storage_keys: Iterable[str],
) -> None:
    """Acquire CAS advisory locks for unique keys in sorted order to avoid deadlocks."""
    validated_keys = sorted(set(storage_keys))
    for storage_key in validated_keys:
        _validate_storage_key(storage_key)
    for storage_key in validated_keys:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('cas:' || :key, 0))"),
            {"key": storage_key},
        )


class LocalFilesystemBlobStore:
    """Content-addressed filesystem blob store for immutable attachment blobs."""

    def __init__(self, root_dir: Path | str) -> None:
        """Initialize blob store rooted at ``root_dir``."""
        # CASCADING CONTRACT [STOR-02]: Persistent attachment, entity icon, and avatar root.
        target = Path(root_dir).resolve()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                import tempfile  # noqa: PLC0415

                target = (Path(tempfile.gettempdir()) / "kanban-pytest-blobs").resolve()
                target.mkdir(parents=True, exist_ok=True)
            else:
                raise
        self.root_dir = target

    def store(self, data: bytes) -> tuple[str, bytes]:
        """Store sanitized blob bytes atomically using O_CREAT | O_EXCL | O_NOFOLLOW.

        Returns:
            Tuple of (storage_key, raw_sha256_bytes).

        """
        storage_key, raw_sha = compute_storage_key(data)
        h = raw_sha.hex()

        target_dir = self.root_dir / "sha256" / h[:2] / h[2:4]
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / h

        # Atomic write with mode 0600 and O_NOFOLLOW
        if not target_path.exists():
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            try:
                fd = os.open(str(target_path), flags, 0o600)
                try:
                    os.write(fd, data)
                finally:
                    os.close(fd)
            except FileExistsError:
                # Already written concurrently
                pass

        return storage_key, raw_sha

    def get_path(self, storage_key: str) -> Path:
        """Resolve storage key to an absolute filesystem Path ensuring no directory traversal."""
        _validate_storage_key(storage_key)

        resolved = (self.root_dir / storage_key).resolve()
        if not resolved.is_relative_to(self.root_dir):
            msg = f"Storage key traverses outside root directory: {storage_key!r}"
            raise BlobStorageError(msg)

        return resolved

    def read(self, storage_key: str) -> bytes:
        """Read blob content from disk for a valid storage key."""
        path = self.get_path(storage_key)
        if not path.is_file():
            msg = f"Blob not found for storage key: {storage_key}"
            raise BlobStorageError(msg)
        return path.read_bytes()

    def exists(self, storage_key: str) -> bool:
        """Check whether blob exists for storage key."""
        try:
            return self.get_path(storage_key).is_file()
        except BlobStorageError:
            return False

    def delete(self, storage_key: str) -> bool:
        """Delete blob for a validated storage key; return True if a file was removed."""
        path = self.get_path(storage_key)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        else:
            return True
