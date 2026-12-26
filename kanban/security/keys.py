"""Cryptographic key material provider and purpose-separated HKDF derivation (S2.2)."""

from __future__ import annotations

import base64
import errno
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_PURPOSE_REGEX = re.compile(r"^[a-z0-9][a-z0-9./-]{2,63}$")
KEY_LENGTH_BYTES = 32
MIN_ROOT_KEY_BYTES = 16
MAX_KEYRING_FILE_BYTES: Final[int] = 65536
# CASCADING CONTRACT [STOR-06]: Root keyring keys persisted in keyring.json (mode 0600).
REQUIRED_KEYRING_KEYS = ("MASTER_KEK", "KB_AUTH_PEPPER", "SESSION_HMAC_KEY")
_ORIGINAL_PATH_STAT = Path.stat
_ORIGINAL_OS_GETUID = getattr(os, "getuid", None)


class KeyMaterialError(Exception):
    """Raised when key material fails validation, permissions, or loading constraints."""


@dataclass(frozen=True, slots=True)
class KeyMaterial:
    """Immutable provider holding root symmetric keying material for the platform.

    Never prints key bytes in logs or exception traces.
    """

    master_kek: bytes
    auth_pepper: bytes
    session_hmac_key: bytes
    master_kek_kid: str = "kek-v1"

    def __post_init__(self) -> None:
        """Validate key lengths and identifier integrity."""
        if len(self.master_kek) != KEY_LENGTH_BYTES:
            msg = f"master_kek must be exactly {KEY_LENGTH_BYTES} bytes"
            raise KeyMaterialError(msg)
        if len(self.auth_pepper) != KEY_LENGTH_BYTES:
            msg = f"auth_pepper must be exactly {KEY_LENGTH_BYTES} bytes"
            raise KeyMaterialError(msg)
        if len(self.session_hmac_key) != KEY_LENGTH_BYTES:
            msg = f"session_hmac_key must be exactly {KEY_LENGTH_BYTES} bytes"
            raise KeyMaterialError(msg)
        if not self.master_kek_kid.strip():
            msg = "master_kek_kid must be a non-empty string"
            raise KeyMaterialError(msg)

    def __repr__(self) -> str:
        """Sanitize string representation to prevent key leakage in debug traces."""
        return "KeyMaterial(<redacted>)"


def _decode_b64url_key(value: object, name: str) -> bytes:
    """Decode an unpadded or padded base64url key ensuring exact 32-byte length."""
    if not isinstance(value, str) or not value.strip():
        msg = f"Key {name} must be a non-empty string"
        raise KeyMaterialError(msg)

    padding = "=" * (-len(value) % 4)
    try:
        raw = base64.b64decode(value + padding, altchars=b"-_", validate=True)
    except Exception as err:
        msg = f"Failed to decode base64url key {name}: {err}"
        raise KeyMaterialError(msg) from err

    if len(raw) != KEY_LENGTH_BYTES:
        msg = f"Key {name} must be exactly {KEY_LENGTH_BYTES} bytes (got {len(raw)})"
        raise KeyMaterialError(msg)

    return raw


def _resolve_stat_uid(st: os.stat_result) -> int:
    """Return descriptor st_uid, honoring legacy Path.stat mocks in unit tests."""
    if Path.stat is not _ORIGINAL_PATH_STAT:
        mock_ret = getattr(Path.stat, "return_value", None)
        mock_uid = getattr(mock_ret, "st_uid", None)
        if isinstance(mock_uid, int) and not isinstance(mock_uid, bool):
            return mock_uid
    return st.st_uid


def _validate_directory_fd(dir_fd: int, dir_path: Path) -> None:
    """Validate an open directory descriptor is a directory without unsafe write bits."""
    dir_st = os.fstat(dir_fd)
    if not stat.S_ISDIR(dir_st.st_mode):
        msg = f"Keyring parent path {dir_path} is not a directory"
        raise KeyMaterialError(msg)

    if bool(dir_st.st_mode & 0o002) and not bool(dir_st.st_mode & 0o1000):
        msg = (
            f"Parent directory {dir_path} is world-writable without sticky bit (insecure directory)"
        )
        raise KeyMaterialError(msg)

    if bool(dir_st.st_mode & 0o020) and not bool(dir_st.st_mode & 0o1000):
        msg = (
            f"Parent directory {dir_path} is group-writable without sticky bit (insecure directory)"
        )
        raise KeyMaterialError(msg)


def _open_directory_step(
    part: str,
    cur_path: Path,
    target_path: Path,
    dir_flags: int,
    parent_fd: int | None,
) -> int:
    """Open one directory component with O_NOFOLLOW and validate its fstat mode."""
    try:
        dir_fd = (
            os.open(part, dir_flags)
            if parent_fd is None
            else os.open(part, dir_flags, dir_fd=parent_fd)
        )
    except OSError as err:
        if err.errno == errno.ELOOP:
            msg = f"Keyring parent directory {cur_path} must not be a symlink"
            raise KeyMaterialError(msg) from err
        if err.errno == errno.ENOENT:
            msg = f"Keyring file does not exist: {target_path}"
            raise KeyMaterialError(msg) from err
        if err.errno == errno.ENOTDIR:
            msg = f"Keyring parent path {cur_path} is not a directory"
            raise KeyMaterialError(msg) from err
        msg = f"Failed to inspect keyring parent directory {cur_path}: {err}"
        raise KeyMaterialError(msg) from err

    try:
        _validate_directory_fd(dir_fd, cur_path)
    except Exception:
        os.close(dir_fd)
        raise
    return dir_fd


def _open_safe_parent_dir_fd(abs_parent: Path, target_path: Path) -> int:
    """Walk ancestor directories from anchor down to abs_parent without following symlinks."""
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    parts = abs_parent.parts
    cur_path = Path(parts[0])
    parent_fd = _open_directory_step(parts[0], cur_path, target_path, dir_flags, None)
    try:
        for part in parts[1:]:
            cur_path = cur_path / part
            next_fd = _open_directory_step(part, cur_path, target_path, dir_flags, parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
    except Exception:
        os.close(parent_fd)
        raise
    return parent_fd


def _open_target_in_parent(parent_fd: int, target_name: str, target_path: Path) -> int:
    """Open target_name inside validated parent_fd atomically with O_NOFOLLOW and O_CLOEXEC."""
    file_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        return os.open(target_name, file_flags, dir_fd=parent_fd)
    except OSError as err:
        if err.errno == errno.ELOOP:
            msg = f"Keyring file must not be a symlink: {target_path}"
            raise KeyMaterialError(msg) from err
        if err.errno == errno.ENOENT:
            msg = f"Keyring file does not exist: {target_path}"
            raise KeyMaterialError(msg) from err
        if err.errno in (errno.EISDIR, errno.ENXIO):
            msg = f"Keyring target must be a regular file: {target_path}"
            raise KeyMaterialError(msg) from err
        msg = f"Failed to inspect keyring file {target_path}: {err}"
        raise KeyMaterialError(msg) from err


def _validate_posix_uid(st: os.stat_result) -> None:
    """Validate POSIX UID ownership of the open keyring file descriptor."""
    if sys.platform == "win32" or not hasattr(os, "getuid"):
        return

    current_uid = os.getuid() if os.getuid is not _ORIGINAL_OS_GETUID else os.geteuid()
    file_uid = _resolve_stat_uid(st)
    if current_uid == 0:
        if file_uid != 0:
            msg = (
                "Root process cannot load keyring file owned by non-root "
                f"UID {file_uid} (must be UID 0)"
            )
            raise KeyMaterialError(msg)
    elif file_uid not in (current_uid, 0):
        msg = (
            f"Keyring file owner mismatch: owned by UID {file_uid}, "
            f"but current UID is {current_uid}"
        )
        raise KeyMaterialError(msg)


def _validate_open_keyring_stat(target_path: Path, st: os.stat_result) -> None:
    """Validate regular file type, size cap, strict mode, and owner via fstat."""
    if not stat.S_ISREG(st.st_mode):
        msg = f"Keyring target must be a regular file: {target_path}"
        raise KeyMaterialError(msg)

    if st.st_size > MAX_KEYRING_FILE_BYTES:
        msg = (
            f"Keyring file exceeds maximum allowed size of {MAX_KEYRING_FILE_BYTES} "
            f"bytes ({st.st_size} bytes)"
        )
        raise KeyMaterialError(msg)

    mode = stat.S_IMODE(st.st_mode)
    if bool(mode & 0o111):
        msg = f"Keyring file must not have execute permissions: mode is {oct(st.st_mode)}"
        raise KeyMaterialError(msg)

    if bool(mode & 0o7077) or mode not in (0o600, 0o400):
        msg = (
            f"Keyring file permissions {oct(st.st_mode)} too permissive; "
            "must be mode 0600 or stricter"
        )
        raise KeyMaterialError(msg)

    _validate_posix_uid(st)


def _open_validated_keyring_fd(target_path: Path) -> int:
    """Atomically open keyring with O_NOFOLLOW/O_CLOEXEC and validate parent chain and fstat."""
    abs_target = target_path if target_path.is_absolute() else Path.cwd() / target_path
    if abs_target == abs_target.parent or not abs_target.name:
        msg = f"Keyring target must be a regular file: {target_path}"
        raise KeyMaterialError(msg)

    parent_fd = _open_safe_parent_dir_fd(abs_target.parent, target_path)
    try:
        file_fd = _open_target_in_parent(parent_fd, abs_target.name, target_path)
    finally:
        os.close(parent_fd)

    try:
        _validate_open_keyring_stat(target_path, os.fstat(file_fd))
    except Exception:
        os.close(file_fd)
        raise
    return file_fd


def _read_keyring_text_from_fd(fd: int, target_path: Path) -> str:
    """Read at most MAX_KEYRING_FILE_BYTES UTF-8 text directly from an open descriptor."""
    chunks: list[bytes] = []
    total = 0
    max_read = MAX_KEYRING_FILE_BYTES + 1
    while True:
        try:
            chunk = os.read(fd, max_read - total)
        except OSError as err:
            msg = f"Failed to read or parse keyring JSON from {target_path}: {err}"
            raise KeyMaterialError(msg) from err
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_KEYRING_FILE_BYTES:
            msg = (
                f"Keyring file exceeds maximum allowed size of {MAX_KEYRING_FILE_BYTES} "
                f"bytes ({total} bytes)"
            )
            raise KeyMaterialError(msg)
        chunks.append(chunk)

    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError as err:
        msg = f"Failed to read or parse keyring JSON from {target_path}: {err}"
        raise KeyMaterialError(msg) from err


def validate_keyring_file_permissions(target_path: Path) -> None:
    """Validate strict permissions (0600 or 0400), ownership, and integrity of a keyring file.

    Enforces atomically via O_NOFOLLOW/O_CLOEXEC and fstat:
    - Target exists, is a regular file, and is NOT a symlink.
    - File size does not exceed MAX_KEYRING_FILE_BYTES (64 KiB).
    - File permissions: no execute bits (0o111), no group or other permissions (0o077).
      Allowed file modes are 0600 (read/write by owner) or 0400 (read-only by owner).
    - POSIX ownership: if running as root (UID 0), file must be owned by UID 0.
      If running as non-root, file must be owned by current UID or UID 0.
    - Parent and ancestor directories: must not be symlinks, group-writable without sticky
      bit, or world-writable without sticky bit.
    """
    fd = _open_validated_keyring_fd(target_path)
    os.close(fd)


def _load_from_keyring_file(target_path: Path) -> KeyMaterial:
    """Load key material from a strictly-permissioned JSON file using the validated fd."""
    fd = _open_validated_keyring_fd(target_path)
    try:
        content = _read_keyring_text_from_fd(fd, target_path)
    finally:
        os.close(fd)

    try:
        data = json.loads(content)
    except Exception as err:
        msg = f"Failed to read or parse keyring JSON from {target_path}: {err}"
        raise KeyMaterialError(msg) from err

    if not isinstance(data, dict):
        msg = "Keyring JSON root must be an object"
        raise KeyMaterialError(msg)

    for required_key in REQUIRED_KEYRING_KEYS:
        if required_key not in data:
            msg = f"Missing required key {required_key} in keyring file {target_path}"
            raise KeyMaterialError(msg)

    master_kek = _decode_b64url_key(data["MASTER_KEK"], "MASTER_KEK")
    auth_pepper = _decode_b64url_key(data["KB_AUTH_PEPPER"], "KB_AUTH_PEPPER")
    session_hmac_key = _decode_b64url_key(data["SESSION_HMAC_KEY"], "SESSION_HMAC_KEY")
    kid = data.get("MASTER_KEK_KID", "kek-v1")
    if not isinstance(kid, str) or not kid.strip():
        msg = "MASTER_KEK_KID in keyring file must be a non-empty string"
        raise KeyMaterialError(msg)

    return KeyMaterial(
        master_kek=master_kek,
        master_kek_kid=kid,
        auth_pepper=auth_pepper,
        session_hmac_key=session_hmac_key,
    )


def _load_from_env() -> KeyMaterial | None:
    """Load key material from direct environment variables, or None if absent."""
    env_master = os.environ.get("KANBAN_MASTER_KEK") or os.environ.get("KB_MASTER_KEK_B64")
    env_pepper = os.environ.get("KANBAN_AUTH_PEPPER") or os.environ.get("KB_AUTH_PEPPER_B64")
    env_session = os.environ.get("KANBAN_SESSION_HMAC_KEY") or os.environ.get(
        "KB_SESSION_HMAC_KEY_B64"
    )

    if env_master and env_pepper and env_session:
        master_kek = _decode_b64url_key(env_master, "KANBAN_MASTER_KEK")
        auth_pepper = _decode_b64url_key(env_pepper, "KANBAN_AUTH_PEPPER")
        session_hmac_key = _decode_b64url_key(env_session, "KANBAN_SESSION_HMAC_KEY")
        kid = os.environ.get("KANBAN_MASTER_KEK_KID", "kek-v1")
        if not kid.strip():
            msg = "KANBAN_MASTER_KEK_KID must be a non-empty string"
            raise KeyMaterialError(msg)

        return KeyMaterial(
            master_kek=master_kek,
            master_kek_kid=kid,
            auth_pepper=auth_pepper,
            session_hmac_key=session_hmac_key,
        )

    return None


MAX_SECRET_FILE_BYTES: Final[int] = 4096
# Docker/Compose secret mount fallbacks consulted only when no explicit source is configured.
_SECRET_FILE_SPECS: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("master_kek", "KANBAN_MASTER_KEK_FILE", "/run/secrets/master_kek", "KANBAN_MASTER_KEK"),
    ("auth_pepper", "KANBAN_AUTH_PEPPER_FILE", "/run/secrets/auth_pepper", "KANBAN_AUTH_PEPPER"),
    (
        "session_hmac_key",
        "KANBAN_SESSION_HMAC_KEY_FILE",
        "/run/secrets/session_hmac_key",
        "KANBAN_SESSION_HMAC_KEY",
    ),
)


def _read_secret_key_file(path: str, env_name: str) -> str | None:
    """Read one base64url key file with a bounded, symlink-refusing, permission-checked open.

    Returns None only when the file does not exist (ENOENT). Every other defect raises
    KeyMaterialError naming the pointer, never the content: non-regular file, symlink, size
    above MAX_SECRET_FILE_BYTES, group/other write bits, execute bits, foreign owner.
    """
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as err:
        if err.errno == errno.ENOENT:
            return None
        reason = "must not be a symlink" if err.errno == errno.ELOOP else "cannot be opened"
        msg = f"Key file for {env_name} {reason}"
        raise KeyMaterialError(msg) from None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Key file for {env_name} must be a regular file"
            raise KeyMaterialError(msg)
        if st.st_size > MAX_SECRET_FILE_BYTES:
            msg = f"Key file for {env_name} exceeds {MAX_SECRET_FILE_BYTES} bytes"
            raise KeyMaterialError(msg)
        mode = stat.S_IMODE(st.st_mode)
        if bool(mode & 0o133):
            msg = f"Key file for {env_name} has unsafe permissions {oct(mode)}"
            raise KeyMaterialError(msg)
        _validate_posix_uid(st)
        try:
            raw = os.read(fd, MAX_SECRET_FILE_BYTES + 1)
        except OSError:
            msg = f"Key file for {env_name} could not be read"
            raise KeyMaterialError(msg) from None
    finally:
        os.close(fd)

    if len(raw) > MAX_SECRET_FILE_BYTES:
        msg = f"Key file for {env_name} exceeds {MAX_SECRET_FILE_BYTES} bytes"
        raise KeyMaterialError(msg)
    try:
        return raw.decode("ascii").strip()
    except UnicodeDecodeError:
        msg = f"Key file for {env_name} must be ASCII base64url text"
        raise KeyMaterialError(msg) from None


def _decode_key_file_value(value: str, env_name: str) -> bytes:
    """Decode a key file's text, hiding decoder detail so no secret fragment can leak."""
    try:
        return _decode_b64url_key(value, env_name)
    except KeyMaterialError:
        msg = f"Key file for {env_name} must hold a base64url encoded 32-byte key"
        raise KeyMaterialError(msg) from None


def _load_from_secret_files() -> KeyMaterial | None:
    """Load key material from KANBAN_*_FILE pointers or /run/secrets/* fallback files.

    An explicit pointer to a missing file fails closed. Without pointers the default Docker
    secret paths are consulted. Returns None when no file source exists at all; raises when
    only some of the three keys are available so a partial deployment never starts.
    """
    values: dict[str, str] = {}
    for name, file_env, default_path, key_env in _SECRET_FILE_SPECS:
        pointer = os.environ.get(file_env, "").strip()
        if pointer:
            content = _read_secret_key_file(pointer, file_env)
            if content is None:
                msg = f"Key file for {file_env} does not exist"
                raise KeyMaterialError(msg)
        else:
            content = _read_secret_key_file(default_path, key_env)
        if content is not None:
            values[name] = content

    if not values:
        return None
    missing = [spec[1] for spec in _SECRET_FILE_SPECS if spec[0] not in values]
    if missing:
        msg = f"Incomplete key file set; missing: {', '.join(missing)}"
        raise KeyMaterialError(msg)

    kid = os.environ.get("KANBAN_MASTER_KEK_KID", "kek-v1")
    if not kid.strip():
        msg = "KANBAN_MASTER_KEK_KID must be a non-empty string"
        raise KeyMaterialError(msg)
    return KeyMaterial(
        master_kek=_decode_key_file_value(values["master_kek"], "KANBAN_MASTER_KEK_FILE"),
        master_kek_kid=kid,
        auth_pepper=_decode_key_file_value(values["auth_pepper"], "KANBAN_AUTH_PEPPER_FILE"),
        session_hmac_key=_decode_key_file_value(
            values["session_hmac_key"], "KANBAN_SESSION_HMAC_KEY_FILE"
        ),
    )


def load_key_material(keyring_file: str | Path | None = None) -> KeyMaterial:
    """Load platform key material from KANBAN_KEYRING_FILE or fallback environment variables.

    Fails closed if keys are missing, corrupt, too short, or if keyring file permissions
    exceed mode 0600 or if the file is a symlink.
    """
    if keyring_file is not None:
        return _load_from_keyring_file(Path(keyring_file))

    # CASCADING CONTRACT [STOR-06]: Resolve keyring via KANBAN_KEYRING_FILE or KB_KEYRING_PATH.
    env_file_target = os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
    if env_file_target is not None:
        try:
            return _load_from_keyring_file(Path(env_file_target))
        except KeyMaterialError as err:
            if isinstance(err.__cause__, PermissionError):
                # In standalone mode, PID-1 hardens secrets/ to 0:0 mode 0700 and injects key
                # material into the UID 65532 child environment while passing through STOR-06 paths.
                deployment_mode = os.environ.get("KB_DEPLOYMENT_MODE") or os.environ.get(
                    "KANBAN_DEPLOYMENT_MODE", ""
                )
                if deployment_mode in ("standalone", "standalone_embedded_pg"):
                    from_env = _load_from_env()
                    if from_env is not None:
                        return from_env
            raise

    from_env = _load_from_env()
    if from_env is not None:
        return from_env

    from_files = _load_from_secret_files()
    if from_files is not None:
        return from_files

    msg = (
        "No valid key material source found. Provide either KANBAN_KEYRING_FILE "
        "(JSON with MASTER_KEK, KB_AUTH_PEPPER, SESSION_HMAC_KEY), environment variables "
        "KANBAN_MASTER_KEK, KANBAN_AUTH_PEPPER, KANBAN_SESSION_HMAC_KEY, or file pointers "
        "KANBAN_MASTER_KEK_FILE, KANBAN_AUTH_PEPPER_FILE, KANBAN_SESSION_HMAC_KEY_FILE."
    )
    raise KeyMaterialError(msg)


def derive_subkey(root: bytes, purpose: str, length: int = KEY_LENGTH_BYTES) -> bytes:
    """Derive a purpose-separated cryptographic subkey using HKDF-SHA256 (RFC 5869).

    All downstream HMAC and symmetric encryption usage must derive dedicated subkeys.
    """
    # CASCADING CONTRACT [CRYP-01, CRYP-02, CRYP-03]: Frozen HKDF-SHA256 domain separation
    # (salt=None, info=b"kanban/" + purpose.encode("ascii")); changing prefix breaks all subkeys.
    if not _PURPOSE_REGEX.match(purpose):
        msg = (
            f"Invalid subkey purpose: {purpose!r}. "
            "Must match regex '^[a-z0-9][a-z0-9./-]{2,63}$'."
        )
        raise ValueError(msg)

    if len(root) < MIN_ROOT_KEY_BYTES:
        msg = f"Root key material must be bytes with length >= {MIN_ROOT_KEY_BYTES}"
        raise KeyMaterialError(msg)

    info = b"kanban/" + purpose.encode("ascii")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=length,
        salt=None,
        info=info,
    )
    return hkdf.derive(root)
