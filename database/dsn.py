# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Centralized PostgreSQL DSN resolution and safe URL construction."""

from __future__ import annotations

import errno
import ipaddress
import os
import re
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

from sqlalchemy.engine import URL

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "MAX_SECRET_FILE_BYTES",
    "SecretFileError",
    "build_asyncpg_socket_dsn",
    "build_asyncpg_tcp_dsn",
    "read_secret_file",
    "resolve_agent_runtime_database_dsn",
    "resolve_cli_database_dsn",
    "resolve_socket_dir",
    "resolve_tcp_dsn_from_password_file",
    "resolve_valkey_url_from_acl_file",
]

MAX_SECRET_FILE_BYTES: Final[int] = 4096
_MAX_TCP_PORT: Final[int] = 65535
_MAX_VALKEY_DB_INDEX: Final[int] = 65535
_ASCII_CONTROL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_CONTROL_MIN: Final[int] = 0x80
_C1_CONTROL_MAX: Final[int] = 0x9F
_ALLOWED_SECRET_MODES: Final[frozenset[int]] = frozenset({0o600, 0o400})
_SINGLE_LINE_SEPARATORS: Final[tuple[str, ...]] = ("\n", "\r", "\x85", "\u2028", "\u2029")
_ORIGINAL_OS_GETUID = getattr(os, "getuid", None)
_HOSTNAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_TRUE_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})


class SecretFileError(RuntimeError):
    """Raised when a *_FILE secret pointer cannot be read safely.

    Messages carry only the env var label and an errno name, never file content.
    """


def _validate_secret_dir_fd(dir_fd: int, *, label: str) -> None:
    """Verify an open ancestor directory descriptor is a safe non-group/world-writable dir."""
    dir_st = os.fstat(dir_fd)
    if not stat.S_ISDIR(dir_st.st_mode):
        msg = f"{label}: secret file parent is not a directory"
        raise SecretFileError(msg)
    if (bool(dir_st.st_mode & 0o002) or bool(dir_st.st_mode & 0o020)) and not bool(
        dir_st.st_mode & 0o1000
    ):
        msg = f"{label}: secret file parent directory is group- or world-writable"
        raise SecretFileError(msg)


def _open_secret_dir_step(
    part: str,
    dir_flags: int,
    parent_fd: int | None,
    *,
    label: str,
) -> int:
    """Open one ancestor directory component with O_NOFOLLOW and verify it is a directory."""
    try:
        dir_fd = (
            os.open(part, dir_flags)
            if parent_fd is None
            else os.open(part, dir_flags, dir_fd=parent_fd)
        )
    except OSError as err:
        reason = errno.errorcode.get(err.errno or 0, "EIO")
        msg = f"{label}: cannot open secret file ({reason})"
        raise SecretFileError(msg) from None

    try:
        _validate_secret_dir_fd(dir_fd, label=label)
    except Exception:
        os.close(dir_fd)
        raise
    return dir_fd


def _open_secret_fd_nofollow(path: str | Path, *, label: str) -> int:
    """Walk ancestor directories with O_NOFOLLOW and atomically open the target file."""
    target_path = Path(path)
    abs_target = target_path if target_path.is_absolute() else Path.cwd() / target_path
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if abs_target == abs_target.parent or not abs_target.name:
        try:
            fd = os.open(os.fspath(abs_target), dir_flags)
        except OSError as err:
            reason = errno.errorcode.get(err.errno or 0, "EIO")
            msg = f"{label}: cannot open secret file ({reason})"
            raise SecretFileError(msg) from None
        return fd

    parts = abs_target.parent.parts
    parent_fd = _open_secret_dir_step(parts[0], dir_flags, None, label=label)
    try:
        for part in parts[1:]:
            next_fd = _open_secret_dir_step(part, dir_flags, parent_fd, label=label)
            os.close(parent_fd)
            parent_fd = next_fd
        try:
            return os.open(abs_target.name, dir_flags, dir_fd=parent_fd)
        except OSError as err:
            reason = errno.errorcode.get(err.errno or 0, "EIO")
            msg = f"{label}: cannot open secret file ({reason})"
            raise SecretFileError(msg) from None
    finally:
        os.close(parent_fd)


def _validate_secret_stat(st: os.stat_result, *, label: str, max_bytes: int) -> None:
    """Enforce regular file type, strict 0600/0400 mode, safe st_uid, and size bounds."""
    if not stat.S_ISREG(st.st_mode):
        msg = f"{label}: secret file must be a regular file"
        raise SecretFileError(msg)
    mode = stat.S_IMODE(st.st_mode)
    if mode not in _ALLOWED_SECRET_MODES:
        msg = f"{label}: secret file permissions ({oct(mode)}) must be 0600 or 0400"
        raise SecretFileError(msg)
    getuid_fn = getattr(os, "getuid", None)
    geteuid_fn = getattr(os, "geteuid", None)
    if sys.platform != "win32" and callable(getuid_fn):
        current_uid = (
            getuid_fn()
            if (getuid_fn is not _ORIGINAL_OS_GETUID or not callable(geteuid_fn))
            else geteuid_fn()
        )
        if current_uid == 0:
            if st.st_uid != 0:
                msg = f"{label}: secret file must be owned by root (UID 0)"
                raise SecretFileError(msg)
        elif st.st_uid not in (current_uid, 0):
            msg = f"{label}: secret file owner UID does not match current process UID"
            raise SecretFileError(msg)
    if st.st_size > max_bytes:
        msg = f"{label}: secret file exceeds {max_bytes} bytes"
        raise SecretFileError(msg)


def _read_bounded_regular_file(path: str | Path, *, label: str, max_bytes: int) -> bytes:
    """Open without following symlinks and read at most ``max_bytes`` from a regular file."""
    fd = _open_secret_fd_nofollow(path, label=label)
    try:
        st = os.fstat(fd)
        _validate_secret_stat(st, label=label, max_bytes=max_bytes)
        chunks: list[bytes] = []
        total = 0
        while True:
            try:
                chunk = os.read(fd, max_bytes + 1 - total)
            except OSError:
                msg = f"{label}: secret file read failed"
                raise SecretFileError(msg) from None
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                msg = f"{label}: secret file exceeds {max_bytes} bytes"
                raise SecretFileError(msg)
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks)


def read_secret_file(
    path: str | Path,
    *,
    label: str,
    max_bytes: int = MAX_SECRET_FILE_BYTES,
    single_line: bool = True,
) -> str:
    """Read a bounded UTF-8 secret file and return its text without trailing newlines.

    Contract: the final path component must not be a symlink, the target must be a regular
    file no larger than ``max_bytes``, and the content must be non-empty UTF-8. With
    ``single_line=True`` embedded newlines and NUL bytes are rejected. Every failure raises
    SecretFileError naming only ``label``; the content is never echoed and the underlying
    exception chain is suppressed so no decoded fragment can reach logs.
    """
    raw = _read_bounded_regular_file(path, label=label, max_bytes=max_bytes)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        msg = f"{label}: secret file is not valid UTF-8"
        raise SecretFileError(msg) from None

    value = text.rstrip("\r\n")
    if not value:
        msg = f"{label}: secret file is empty"
        raise SecretFileError(msg)
    if "\x00" in value:
        msg = f"{label}: secret file must contain a single line without NUL bytes"
        raise SecretFileError(msg)
    if single_line and any(sep in value for sep in _SINGLE_LINE_SEPARATORS):
        msg = f"{label}: secret file must contain a single line"
        raise SecretFileError(msg)
    return value


def _reject_control_chars(value: str, *, label: str) -> str:
    """Reject ASCII and C1 control characters in DSN components."""
    if any(_is_control(ch) for ch in value):
        msg = f"{label} contains forbidden control characters"
        raise ValueError(msg)
    return value


def resolve_socket_dir(*, allow_test_env: bool = True) -> str:
    """Resolve the PostgreSQL Unix domain socket directory without insecure /tmp defaults."""
    if allow_test_env:
        for env_key in ("KB_TEST_PGHOST", "PGHOST"):
            raw_override = os.environ.get(env_key, "")
            _reject_control_chars(raw_override, label=env_key)
            override = raw_override.strip()
            if override:
                return override

    if Path("/run/postgresql").is_dir():
        return "/run/postgresql"

    # CASCADING CONTRACT [STOR-07]: Canonical runtime tmpfs directory (/run/kanban).
    for env_key in ("KB_RUN_DIR", "KANBAN_RUN_DIR"):
        raw_run_dir = os.environ.get(env_key, "")
        _reject_control_chars(raw_run_dir, label=env_key)
        run_dir = raw_run_dir.strip()
        if run_dir:
            return run_dir

    return "/run/kanban"


def build_asyncpg_socket_dsn(
    database: str,
    *,
    username: str,
    socket_dir: str,
    password: str | None = None,
) -> str:
    """Build a parameterized asyncpg Unix-socket PostgreSQL DSN via SQLAlchemy URL.create."""
    _reject_control_chars(database, label="database")
    _reject_control_chars(username, label="username")
    _reject_control_chars(socket_dir, label="socket_dir")
    if password is not None:
        _reject_control_chars(password, label="password")
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        database=database,
        query={"host": socket_dir},
    )
    return url.render_as_string(hide_password=False)


def _validate_db_host(raw_host: str, *, label: str) -> str:
    """Validate and normalize a PostgreSQL TCP host (IPv4, raw/bracketed IPv6, or DNS hostname).

    Returns unbracketed IPv6 literals so SQLAlchemy ``URL.create`` wraps ``[addr]`` exactly once,
    while rejecting ``:port`` smuggling, ``%`` zone/percent injection, whitespace, and bad hosts.
    """
    _reject_control_chars(raw_host, label=label)
    host = raw_host.strip()
    if not host:
        msg = f"{label} must be a non-empty hostname or IP address"
        raise ValueError(msg)
    if any(ch.isspace() or ch in "/@?#\\%" for ch in host):
        msg = f"{label} contains forbidden characters"
        raise ValueError(msg)
    if host.startswith("[") or host.endswith("]"):
        if not (host.startswith("[") and host.endswith("]")):
            msg = f"{label} has malformed IPv6 brackets"
            raise ValueError(msg)
        inner = host[1:-1]
        try:
            ipaddress.IPv6Address(inner)
        except ValueError:
            msg = f"{label} is not a valid IPv6 address"
            raise ValueError(msg) from None
        return inner
    if _is_ipv4_literal(host):
        return host
    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            msg = f"{label} is not a valid IPv6 address (port smuggling is disallowed)"
            raise ValueError(msg) from None
        return host
    if not _HOSTNAME_RE.fullmatch(host):
        msg = f"{label} must be a valid DNS hostname or IP address"
        raise ValueError(msg)
    return host


def build_asyncpg_tcp_dsn(
    database: str,
    *,
    username: str,
    host: str,
    port: int = 5432,
    password: str | None = None,
) -> str:
    """Build a parameterized asyncpg TCP PostgreSQL DSN via SQLAlchemy URL.create."""
    _reject_control_chars(database, label="database")
    _reject_control_chars(username, label="username")
    clean_host = _validate_db_host(host, label="host")
    if password is not None:
        _reject_control_chars(password, label="password")
    port_obj: object = port
    if (
        isinstance(port_obj, bool)
        or not isinstance(port_obj, int)
        or not 1 <= port_obj <= _MAX_TCP_PORT
    ):
        msg = f"port must be an integer between 1 and {_MAX_TCP_PORT}"
        raise ValueError(msg)
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        host=clean_host,
        port=port,
        database=database,
    )
    return url.render_as_string(hide_password=False)


def resolve_cli_database_dsn(
    *,
    env_keys: Sequence[str],
    default_user_env: Sequence[str],
    default_user: str,
    default_db_env: Sequence[str],
    default_db: str,
) -> str:
    """Resolve explicit database DSN env var or build an asyncpg Unix-socket DSN."""
    for env_key in env_keys:
        raw_explicit = os.environ.get(env_key, "")
        _reject_control_chars(raw_explicit, label=env_key)
        explicit = raw_explicit.strip()
        if explicit:
            return explicit

    username = default_user
    for env_key in default_user_env:
        candidate = os.environ.get(env_key, "").strip()
        if candidate:
            username = candidate
            break

    dbname = default_db
    for env_key in default_db_env:
        candidate = os.environ.get(env_key, "").strip()
        if candidate:
            dbname = candidate
            break

    password = os.environ.get("PGPASSWORD", "") or None
    socket_dir = resolve_socket_dir()
    return build_asyncpg_socket_dsn(
        dbname,
        username=username,
        socket_dir=socket_dir,
        password=password,
    )


def _is_control(ch: str) -> bool:
    """Return True for ASCII control characters, DEL, and Unicode C1 control chars."""
    cp = ord(ch)
    return cp < _ASCII_CONTROL_LIMIT or cp == _ASCII_DEL or _C1_CONTROL_MIN <= cp <= _C1_CONTROL_MAX


def _parse_port(raw: str, *, label: str, default: int) -> int:
    """Parse a TCP port env value, rejecting non-numeric and out-of-range input."""
    candidate = raw.strip()
    if not candidate:
        return default
    if not candidate.isascii() or not candidate.isdigit():
        msg = f"{label} must be a decimal TCP port"
        raise ValueError(msg)
    port = int(candidate)
    if not 1 <= port <= _MAX_TCP_PORT:
        msg = f"{label} must be between 1 and {_MAX_TCP_PORT}"
        raise ValueError(msg)
    return port


def resolve_tcp_dsn_from_password_file(  # noqa: PLR0913
    *,
    default_user: str,
    password_file_envs: Sequence[str],
    fallback_password_envs: Sequence[str] = (),
    default_db: str = "kanban",
    host_env: str = "KANBAN_DB_HOST",
    port_env: str = "KANBAN_DB_PORT",
    user_env: str = "KANBAN_DB_USER",
    db_env: str = "KANBAN_DB_NAME",
) -> str | None:
    """Assemble an asyncpg TCP DSN from host/port/db/user env vars plus a *_FILE password.

    Returns None when ``host_env`` is unset (caller falls back to its legacy source). The
    first non-empty pointer in ``password_file_envs`` is read via read_secret_file and a
    configured but unreadable pointer fails closed with SecretFileError. If no pointer is
    configured, ``fallback_password_envs`` (legacy plain env values) are tried in order, else
    the DSN is built passwordless. The URL is assembled with ``URL.create`` so the
    password is never interpolated into a string by hand.
    """
    raw_host = _reject_control_chars(os.environ.get(host_env, ""), label=host_env)
    if not raw_host.strip():
        return None
    host = _validate_db_host(raw_host, label=host_env)
    raw_user = _reject_control_chars(os.environ.get(user_env, ""), label=user_env)
    username = raw_user.strip() or default_user
    raw_db = _reject_control_chars(os.environ.get(db_env, ""), label=db_env)
    database = raw_db.strip() or default_db
    port = _parse_port(os.environ.get(port_env, ""), label=port_env, default=5432)

    password: str | None = None
    for pw_file_key in password_file_envs:
        pw_file = os.environ.get(pw_file_key, "").strip()
        if pw_file:
            password = read_secret_file(pw_file, label=pw_file_key)
            _reject_control_chars(password, label=pw_file_key)
            break
    if password is None:
        for pw_key in fallback_password_envs:
            raw_candidate = _reject_control_chars(os.environ.get(pw_key, ""), label=pw_key)
            candidate = raw_candidate.strip()
            if candidate:
                password = candidate
                break

    return build_asyncpg_tcp_dsn(
        database,
        username=username,
        host=host,
        port=port,
        password=password,
    )


def resolve_agent_runtime_database_dsn() -> str | None:
    """Resolve the isolated PostgreSQL DSN for kanban_agent_runtime secret unwrapping.

    Never falls back to DATABASE_URL, KANBAN_DB_USER, KANBAN_DB_PASSWORD_FILE,
    KANBAN_DB_PASSWORD, or PGPASSWORD. Returns None when no agent-runtime credential
    or URL is configured.
    """
    for env_key in ("KANBAN_AGENT_RUNTIME_DATABASE_URL", "KB_AGENT_RUNTIME_DATABASE_URL"):
        raw_explicit = _reject_control_chars(os.environ.get(env_key, ""), label=env_key)
        explicit = raw_explicit.strip()
        if explicit:
            return explicit

    pw_file = _reject_control_chars(
        os.environ.get("KANBAN_AGENT_RUNTIME_PASSWORD_FILE", ""),
        label="KANBAN_AGENT_RUNTIME_PASSWORD_FILE",
    ).strip()
    pw_env = _reject_control_chars(
        os.environ.get("KANBAN_AGENT_RUNTIME_PASSWORD", ""),
        label="KANBAN_AGENT_RUNTIME_PASSWORD",
    ).strip()
    if not pw_file and not pw_env:
        return None

    tcp_dsn = resolve_tcp_dsn_from_password_file(
        default_user="kanban_agent_runtime",
        password_file_envs=("KANBAN_AGENT_RUNTIME_PASSWORD_FILE",),
        fallback_password_envs=("KANBAN_AGENT_RUNTIME_PASSWORD",),
        user_env="KANBAN_AGENT_RUNTIME_DB_USER",
    )
    if tcp_dsn is not None:
        return tcp_dsn

    password = (
        read_secret_file(pw_file, label="KANBAN_AGENT_RUNTIME_PASSWORD_FILE") if pw_file else pw_env
    )
    _reject_control_chars(password, label="KANBAN_AGENT_RUNTIME_PASSWORD_FILE")
    raw_user = _reject_control_chars(
        os.environ.get("KANBAN_AGENT_RUNTIME_DB_USER", ""),
        label="KANBAN_AGENT_RUNTIME_DB_USER",
    )
    username = raw_user.strip() or "kanban_agent_runtime"
    raw_db = _reject_control_chars(os.environ.get("KANBAN_DB_NAME", ""), label="KANBAN_DB_NAME")
    database = raw_db.strip() or "kanban"
    return build_asyncpg_socket_dsn(
        database,
        username=username,
        socket_dir=resolve_socket_dir(),
        password=password,
    )


def _parse_valkey_credentials(content: str, *, label: str) -> tuple[str, str]:
    """Extract (username, password) from the first meaningful line of a Valkey ACL file.

    Accepted forms: ``user:password`` (split on the first colon) or Valkey ACL syntax
    ``user <name> ... ><password> ...``. Errors never include the line content.
    """
    line = ""
    for raw_line in content.splitlines():
        candidate = raw_line.strip()
        if candidate and not candidate.startswith("#"):
            line = candidate
            break
    if not line:
        msg = f"{label}: ACL file has no credential line"
        raise SecretFileError(msg)

    username = ""
    password = ""
    if line.startswith("user "):
        tokens = line.split()
        username = tokens[1] if len(tokens) > 1 else ""
        password = next((tok[1:] for tok in tokens[2:] if tok.startswith(">")), "")
    else:
        username, _, password = line.partition(":")

    if not username or not password:
        msg = f"{label}: ACL file must define a username and password"
        raise SecretFileError(msg)
    if any(_is_control(ch) for ch in username + password):
        msg = f"{label}: ACL credentials contain control characters"
        raise SecretFileError(msg)
    return username, password


def _validate_ipv6_host(host: str, *, bracketed: bool) -> str:
    """Validate an IPv6 literal (raw or bracketed) and return canonical '[addr]'."""
    inner = host[1:-1] if bracketed else host
    if bracketed and not (host.startswith("[") and host.endswith("]")):
        msg = "KANBAN_VALKEY_HOST has malformed IPv6 brackets"
        raise ValueError(msg)
    try:
        ipaddress.IPv6Address(inner)
    except ValueError:
        msg = "KANBAN_VALKEY_HOST is not a valid IPv6 address"
        raise ValueError(msg) from None
    return f"[{inner}]"


def _is_ipv4_literal(host: str) -> bool:
    """Return True if host is a valid IPv4 literal."""
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return True


def _validate_valkey_host(raw_host: str) -> str:
    """Validate and normalize KANBAN_VALKEY_HOST as IPv4, bracketed IPv6, or hostname."""
    if any(_is_control(ch) for ch in raw_host):
        msg = "KANBAN_VALKEY_HOST contains forbidden whitespace or control characters"
        raise ValueError(msg)
    host = raw_host.strip() or "valkey"
    if any(ch.isspace() or ch in "/@?#\\%" for ch in host):
        msg = "KANBAN_VALKEY_HOST contains forbidden characters"
        raise ValueError(msg)
    if host.startswith("[") or host.endswith("]"):
        return _validate_ipv6_host(host, bracketed=True)
    if _is_ipv4_literal(host):
        return host
    if ":" in host:
        return _validate_ipv6_host(host, bracketed=False)
    if not _HOSTNAME_RE.fullmatch(host):
        msg = "KANBAN_VALKEY_HOST must be a valid DNS hostname or IP address"
        raise ValueError(msg)
    return host


def resolve_valkey_url_from_acl_file(
    *,
    acl_file_env: str = "KANBAN_VALKEY_ACL_FILE",
) -> str | None:
    """Build a redis:// (or rediss://) URL from KANBAN_VALKEY_ACL_FILE plus host/port/db env.

    Returns None when ``acl_file_env`` is unset. Host defaults to ``valkey``, port to 6379,
    db index to 0, and KANBAN_VALKEY_TLS=1 selects ``rediss``. Username and password are
    percent-encoded with no safe characters. Failures raise SecretFileError or ValueError
    carrying no credential material.
    """
    acl_path = os.environ.get(acl_file_env, "").strip()
    if not acl_path:
        return None

    content = read_secret_file(acl_path, label=acl_file_env, single_line=False)
    username, password = _parse_valkey_credentials(content, label=acl_file_env)

    host = _validate_valkey_host(os.environ.get("KANBAN_VALKEY_HOST", ""))
    port = _parse_port(
        os.environ.get("KANBAN_VALKEY_PORT", ""), label="KANBAN_VALKEY_PORT", default=6379
    )

    raw_db = os.environ.get("KANBAN_VALKEY_DB", "").strip() or "0"
    if not raw_db.isascii() or not raw_db.isdigit() or int(raw_db) > _MAX_VALKEY_DB_INDEX:
        msg = "KANBAN_VALKEY_DB must be a non-negative integer database index"
        raise ValueError(msg)

    scheme = (
        "rediss"
        if os.environ.get("KANBAN_VALKEY_TLS", "").strip().lower() in _TRUE_VALUES
        else "redis"
    )
    return (
        f"{scheme}://{quote(username, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{int(raw_db)}"
    )
