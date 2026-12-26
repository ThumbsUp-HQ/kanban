# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Centralized PostgreSQL DSN resolution and safe URL construction."""

from __future__ import annotations

import errno
import os
import stat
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
_TRUE_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})


class SecretFileError(RuntimeError):
    """Raised when a *_FILE secret pointer cannot be read safely.

    Messages carry only the env var label and an errno name, never file content.
    """


def _read_bounded_regular_file(path: str | Path, *, label: str, max_bytes: int) -> bytes:
    """Open without following symlinks and read at most ``max_bytes`` from a regular file."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as err:
        reason = errno.errorcode.get(err.errno or 0, "EIO")
        msg = f"{label}: cannot open secret file ({reason})"
        raise SecretFileError(msg) from None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"{label}: secret file must be a regular file"
            raise SecretFileError(msg)
        if st.st_size > max_bytes:
            msg = f"{label}: secret file exceeds {max_bytes} bytes"
            raise SecretFileError(msg)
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
    if single_line and ("\n" in value or "\r" in value or "\x00" in value):
        msg = f"{label}: secret file must contain a single line"
        raise SecretFileError(msg)
    return value


def resolve_socket_dir(*, allow_test_env: bool = True) -> str:
    """Resolve the PostgreSQL Unix domain socket directory without insecure /tmp defaults."""
    if allow_test_env:
        for env_key in ("KB_TEST_PGHOST", "PGHOST"):
            override = os.environ.get(env_key, "").strip()
            if override:
                return override

    if Path("/run/postgresql").is_dir():
        return "/run/postgresql"

    # CASCADING CONTRACT [STOR-07]: Canonical runtime tmpfs directory (/run/kanban).
    for env_key in ("KB_RUN_DIR", "KANBAN_RUN_DIR"):
        run_dir = os.environ.get(env_key, "").strip()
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
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        database=database,
        query={"host": socket_dir},
    )
    return url.render_as_string(hide_password=False)


def build_asyncpg_tcp_dsn(
    database: str,
    *,
    username: str,
    host: str,
    port: int = 5432,
    password: str | None = None,
) -> str:
    """Build a parameterized asyncpg TCP PostgreSQL DSN via SQLAlchemy URL.create."""
    url = URL.create(
        drivername="postgresql+asyncpg",
        username=username,
        password=password or None,
        host=host,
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
        explicit = os.environ.get(env_key, "").strip()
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
    """Return True for ASCII control characters and DEL."""
    return ord(ch) < _ASCII_CONTROL_LIMIT or ord(ch) == _ASCII_DEL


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
    host = os.environ.get(host_env, "").strip()
    if not host:
        return None
    username = os.environ.get(user_env, "").strip() or default_user
    database = os.environ.get(db_env, "").strip() or default_db
    port = _parse_port(os.environ.get(port_env, ""), label=port_env, default=5432)

    password: str | None = None
    for pw_file_key in password_file_envs:
        pw_file = os.environ.get(pw_file_key, "").strip()
        if pw_file:
            password = read_secret_file(pw_file, label=pw_file_key)
            break
    if password is None:
        for pw_key in fallback_password_envs:
            candidate = os.environ.get(pw_key, "").strip()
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

    host = os.environ.get("KANBAN_VALKEY_HOST", "").strip() or "valkey"
    if any(ch in host for ch in "/@?#\\ ") or any(_is_control(ch) for ch in host):
        msg = "KANBAN_VALKEY_HOST contains forbidden characters"
        raise ValueError(msg)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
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
