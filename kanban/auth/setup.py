# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""First-boot setup bootstrap service and claim handling (KB-P2-12)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import errno
import hashlib
import hmac
import logging
import os
import re
import secrets
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

from database.session import RLSContext, bind_rls_context
from kanban.api.problems import ProblemException
from kanban.auth.local.hashing import DUMMY_HASH, hash_password, verify_password
from kanban.security.keys import derive_subkey, load_key_material
from kanban.storage_contracts import resolve_run_dir

if TYPE_CHECKING:
    from io import TextIOBase

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.security.keys import KeyMaterial
    from kanban.settings import Settings

logger = logging.getLogger(__name__)

SETUP_TOKEN_PREFIX: Final[str] = "kb_setup_"  # noqa: S105
SETUP_TOKEN_REGEX: Final[re.Pattern[str]] = re.compile(r"\Akb_setup_[A-Za-z0-9_-]{43}\Z")
# CASCADING CONTRACT [CRYP-02]: Frozen KB_AUTH_PEPPER HKDF purpose for first-boot setup tokens.
SETUP_SUBKEY_PURPOSE: Final[str] = "setup/claim-token"
DEFAULT_SETUP_TTL_SECONDS: Final[int] = 3600
SETUP_TOKEN_FILE_ENV_VARS: Final[tuple[str, ...]] = (
    "KB_SETUP_TOKEN_FILE",
    "KB_SETUP_TOKEN_PATH",
    "KANBAN_SETUP_TOKEN_PATH",
    "KANBAN_SETUP_TOKEN_FILE",
)
_PRIVATE_DIR_MODE: Final[int] = 0o700
_PRIVATE_FILE_MODE: Final[int] = 0o600


class _SymlinkTargetError(OSError):
    """Raised when a setup token target path or ancestor directory is a symlink."""


def _resolve_setup_token_path(settings: Settings | None) -> str:
    """Resolve explicit setup token file override or canonical STOR-07 runtime path."""
    for env_name in SETUP_TOKEN_FILE_ENV_VARS:
        raw = os.environ.get(env_name, "").strip()
        if raw:
            return raw
    return str(resolve_run_dir(settings=settings) / "setup_token")


def _reject_symlink_components(target: Path) -> None:
    """Reject symlinked target paths or symlinked ancestor directories (CWE-377)."""
    check_target = target if target.is_absolute() else Path.cwd() / target
    if check_target.is_symlink():
        msg = f"Refusing to write setup token to symlinked path: {target}"
        raise _SymlinkTargetError(errno.ELOOP, msg)
    for ancestor in check_target.parents:
        if ancestor.is_symlink():
            msg = f"Refusing to write setup token under symlinked directory: {ancestor}"
            raise _SymlinkTargetError(errno.ELOOP, msg)


def _ensure_private_parent_dir(parent: Path) -> None:
    """Create missing parent directories with mode 0o700 and reject symlinks."""
    missing_dirs: list[Path] = []
    cur = parent
    while cur != cur.parent and not cur.exists():
        if cur.is_symlink():
            msg = f"Refusing to traverse symlinked directory: {cur}"
            raise _SymlinkTargetError(errno.ELOOP, msg)
        missing_dirs.append(cur)
        cur = cur.parent

    if not missing_dirs:
        parent.mkdir(mode=_PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    else:
        for directory in reversed(missing_dirs):
            directory.mkdir(mode=_PRIVATE_DIR_MODE, parents=True, exist_ok=True)
            if directory.is_symlink():
                msg = f"Refusing to use symlinked parent directory: {directory}"
                raise _SymlinkTargetError(errno.ELOOP, msg)

    if parent.is_symlink():
        msg = f"Refusing to use symlinked parent directory: {parent}"
        raise _SymlinkTargetError(errno.ELOOP, msg)


def _replace_if_not_symlink(tmp_path: Path, target: Path) -> None:
    """Atomically replace target with tmp_path unless target or parent became a symlink."""
    if target.is_symlink() or target.parent.is_symlink():
        msg = f"Refusing to replace symlinked setup token path: {target}"
        raise _SymlinkTargetError(errno.ELOOP, msg)
    tmp_path.replace(target)


def _write_secret_atomic(target: Path, secret: str) -> None:
    """Write secret atomically via a private temp file born with mode 0o600."""
    _reject_symlink_components(target)
    _ensure_private_parent_dir(target.parent)

    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(str(tmp_path), flags, _PRIVATE_FILE_MODE)
    try:
        try:
            payload = secret.encode("utf-8")
            view = memoryview(payload)
            written = 0
            while written < len(view):
                count = os.write(fd, view[written:])
                if count <= 0:
                    msg = "Short write while persisting setup token"
                    raise OSError(errno.EIO, msg)
                written += count
            os.fsync(fd)
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

        _replace_if_not_symlink(tmp_path, target)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def generate_setup_token() -> str:
    r"""Generate a single-use 256-bit setup claim token matching \Akb_setup_[A-Za-z0-9_-]{43}\Z."""
    raw = secrets.token_bytes(32)
    b64 = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"{SETUP_TOKEN_PREFIX}{b64}"


def hash_setup_token(token: str, pepper: bytes) -> bytes:
    """Derive dedicated subkey and compute HMAC-SHA256 at-rest digest."""
    subkey = derive_subkey(pepper, SETUP_SUBKEY_PURPOSE)
    return hmac.new(subkey, token.encode("ascii"), hashlib.sha256).digest()


class SetupBootstrapService:
    """Service managing first-boot token issuance and initial administrator claiming."""

    def __init__(
        self,
        session_factory: RLSSessionFactory,
        *,
        key_material: KeyMaterial | None = None,
        settings: Settings | None = None,
    ) -> None:
        """Initialize setup bootstrap service with dependencies."""
        self._session_factory = session_factory
        self._key_material = key_material
        self._settings = settings

    def _resolve_key_material(self) -> KeyMaterial:
        if self._key_material is not None:
            return self._key_material
        self._key_material = load_key_material()
        return self._key_material

    async def is_initialized(self, session: AsyncSession) -> bool:
        """Check whether the instance has already been claimed by at least one user."""
        res = await session.execute(text("SELECT kb_auth.setup_is_initialized()"))
        return bool(res.scalar_one())

    async def mint_token_if_uninitialized(
        self,
        *,
        ttl_seconds: int = DEFAULT_SETUP_TTL_SECONDS,
        stdout: TextIOBase | None = None,
    ) -> str | None:
        """Mint single-use setup token if 0 users exist and print URL to stdout."""
        km = self._resolve_key_material()
        raw_token = generate_setup_token()
        token_hmac = hash_setup_token(raw_token, km.auth_pepper)

        anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
        async with self._session_factory.session(anon_ctx) as session:
            res = await session.execute(
                text("SELECT kb_auth.setup_mint_token(:hmac, :ttl)"),
                {"hmac": token_hmac, "ttl": ttl_seconds},
            )
            minted = bool(res.scalar_one())

        if not minted:
            return None

        origin = "http://localhost:8080"
        if self._settings is not None:
            origin = self._settings.effective_origin

        # CASCADING CONTRACT [STOR-07]: Ephemeral runtime setup token file under /run/kanban.
        token_file = _resolve_setup_token_path(self._settings)

        written_path = await asyncio.to_thread(self._persist_token, token_file, raw_token)
        file_hint = (
            f" (claim token written to {written_path})"
            if written_path
            else " (token claim available via setup wizard)"
        )

        out_stream = stdout if stdout is not None else sys.stdout
        out_stream.write(
            f"👍 First-boot setup URL: {origin}/setup?token=[REDACTED:SETUP_TOKEN]{file_hint}\n"
        )
        out_stream.flush()

        return raw_token

    @staticmethod
    def _build_fallback_paths() -> list[Path]:
        """Return ordered private fallback paths (never world-writable /tmp)."""
        fallbacks: list[Path] = []
        for env_name in ("KB_DATA_DIR", "KANBAN_DATA_DIR"):
            raw_data = os.environ.get(env_name, "").strip()
            if raw_data:
                fallbacks.append(Path(raw_data) / "secrets" / "setup_token")
                break
        for env_name in ("KB_RUN_DIR", "KANBAN_RUN_DIR"):
            raw_run = os.environ.get(env_name, "").strip()
            if raw_run:
                fallbacks.append(Path(raw_run) / "setup_token")
                break
        fallbacks.extend(
            [
                Path("/var/lib/kanban/data/secrets/setup_token"),
                Path("/var/lib/kanban/data/setup_token"),
                Path("/var/lib/kanban/setup_token"),
            ]
        )
        return fallbacks

    @staticmethod
    def _persist_fallback_token(primary: Path, secret: str) -> str | None:
        """Try ordered private fallback paths after a primary PermissionError."""
        for fb in SetupBootstrapService._build_fallback_paths():
            if fb == primary:
                continue
            try:
                _write_secret_atomic(fb, secret)
            except _SymlinkTargetError as exc:
                logger.warning("Refusing symlinked fallback setup token path %s: %s", fb, exc)
                return None
            except OSError:
                continue
            logger.info("Persisted setup token to fallback path %s", fb)
            return str(fb)
        return None

    @staticmethod
    def _persist_token(dest: str, secret: str) -> str | None:
        """Atomically persist raw claim token to dest with 0o600 permissions from birth.

        Falls back only on PermissionError to explicit private env/canonical runtime
        paths (never to world-writable /tmp). Symlinked targets/parents fail closed.
        """
        if not dest or not dest.strip():
            return None

        primary = Path(dest)
        try:
            _write_secret_atomic(primary, secret)
        except _SymlinkTargetError as exc:
            logger.warning("Refusing symlinked setup token path %s: %s", dest, exc)
            return None
        except PermissionError:
            logger.warning(
                "Permission denied writing setup token to %s; attempting fallback",
                dest,
            )
            return SetupBootstrapService._persist_fallback_token(primary, secret)
        except OSError:
            return None
        return str(primary)

    async def claim_initial_admin(  # noqa: PLR0913
        self,
        session: AsyncSession,
        *,
        token: str,
        username: str,
        display_name: str,
        email: str,
        password: str,
        workspace_name: str | None = None,
        workspace_slug: str | None = None,
        project_name: str | None = None,
        project_key: str | None = None,
    ) -> tuple[str, str, str]:
        """Atomically claim instance, provision first SERVER_ADMIN, and return IDs."""
        km = self._resolve_key_material()

        if not SETUP_TOKEN_REGEX.match(token):
            # Equalize timing with dummy Argon2 verify on malformed format
            await verify_password(DUMMY_HASH, "dummy_password_for_timing", pepper=km.auth_pepper)
            raise ProblemException(
                code="SETUP_TOKEN_INVALID",
                status=401,
                title="Setup Token Invalid",
                detail="The setup token is invalid, expired, or has already been used.",
            )

        token_hmac = hash_setup_token(token, km.auth_pepper)
        password_hash = await hash_password(password, pepper=km.auth_pepper)

        res = await session.execute(
            text(
                "SELECT principal_id, workspace_id, local_card_id "
                "FROM kb_auth.setup_consume_and_create_admin("
                "  :token_hmac, :username, :display_name, :email, :password_hash"
                ")"
            ),
            {
                "token_hmac": token_hmac,
                "username": username,
                "display_name": display_name,
                "email": email,
                "password_hash": password_hash,
            },
        )
        row = res.mappings().first()

        if row is None:
            raise ProblemException(
                code="SETUP_TOKEN_INVALID",
                status=401,
                title="Setup Token Invalid",
                detail="The setup token is invalid, expired, or has already been used.",
            )

        principal_id = row["principal_id"]
        workspace_id = row["workspace_id"]
        local_card_id = row["local_card_id"]

        admin_principal_id = (
            principal_id if isinstance(principal_id, uuid.UUID) else uuid.UUID(str(principal_id))
        )
        admin_workspace_id = (
            workspace_id if isinstance(workspace_id, uuid.UUID) else uuid.UUID(str(workspace_id))
        )

        await bind_rls_context(
            session,
            RLSContext(principal_id=admin_principal_id, workspace_id=admin_workspace_id),
        )

        # Update initial workspace name & slug while preserving General (👍) icon seed
        ws_name = (workspace_name or "General").strip()
        ws_slug = (workspace_slug or "default").strip()
        await session.execute(
            text("UPDATE workspaces SET name = :name, slug = :slug WHERE id = :ws_id"),
            {"name": ws_name, "slug": ws_slug, "ws_id": workspace_id},
        )

        # Provision initial project if provided
        p_name = (project_name or "Default Project").strip()
        p_key = (project_key or "KAN").strip().upper()
        p_check = await session.execute(
            text("SELECT id FROM projects WHERE workspace_id = :ws_id AND identifier = :p_key"),
            {"ws_id": workspace_id, "p_key": p_key},
        )
        if p_check.first() is None:
            proj_res = await session.execute(text("SELECT uuidv7()"))
            proj_id = proj_res.scalar_one()

            await session.execute(
                text(
                    "INSERT INTO objects ("
                    "  id, object_type, workspace_id, project_id, canonical_key, "
                    "  display_title, created_by_id, created_at"
                    ") VALUES ("
                    "  :proj_id, 'project'::object_kind, :ws_id, NULL, :p_key, "
                    "  :p_name, :p_id, clock_timestamp()"
                    ")"
                ),
                {
                    "proj_id": proj_id,
                    "ws_id": workspace_id,
                    "p_key": p_key,
                    "p_name": p_name,
                    "p_id": principal_id,
                },
            )
            await session.execute(
                text(
                    "INSERT INTO projects ("
                    "  id, object_type, workspace_id, identifier, name, description_markdown"
                    ") VALUES ("
                    "  :proj_id, 'project'::object_kind, :ws_id, :p_key, :p_name, ''"
                    ")"
                ),
                {
                    "proj_id": proj_id,
                    "ws_id": workspace_id,
                    "p_key": p_key,
                    "p_name": p_name,
                },
            )

        return (
            str(principal_id),
            str(workspace_id),
            str(local_card_id),
        )


async def mint_setup_token_if_uninitialized(
    session_factory: RLSSessionFactory,
    *,
    key_material: KeyMaterial | None = None,
    settings: Settings | None = None,
    ttl_seconds: int = DEFAULT_SETUP_TTL_SECONDS,
    stdout: TextIOBase | None = None,
) -> str | None:
    """Mint setup token on startup if uninitialized."""
    svc = SetupBootstrapService(session_factory, key_material=key_material, settings=settings)
    return await svc.mint_token_if_uninitialized(ttl_seconds=ttl_seconds, stdout=stdout)
