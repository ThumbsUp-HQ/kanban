# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for *_FILE secret loading, TCP DSN assembly, and Valkey ACL URL assembly."""

from __future__ import annotations

import asyncio
import base64
import os
from types import SimpleNamespace
from typing import TYPE_CHECKING, NoReturn
from urllib.parse import unquote, urlparse

import pytest
from sqlalchemy.engine import make_url

from database.dsn import (
    SecretFileError,
    read_secret_file,
    resolve_agent_runtime_database_dsn,
    resolve_tcp_dsn_from_password_file,
    resolve_valkey_url_from_acl_file,
)
from database.migrations import env as migrations_env
from database.outbox.relay import resolve_relay_database_dsn, resolve_relay_valkey_url

if TYPE_CHECKING:
    from pathlib import Path

_ENV_KEYS = (
    "KANBAN_DB_HOST",
    "KANBAN_DB_PORT",
    "KANBAN_DB_NAME",
    "KANBAN_DB_USER",
    "KANBAN_DB_PASSWORD_FILE",
    "KANBAN_DB_PASSWORD",
    "KANBAN_RELAY_PASSWORD_FILE",
    "KANBAN_RELAY_PASSWORD",
    "KANBAN_RELAY_DATABASE_URL",
    "KANBAN_AGENT_RUNTIME_DB_USER",
    "KANBAN_AGENT_RUNTIME_PASSWORD_FILE",
    "KANBAN_AGENT_RUNTIME_PASSWORD",
    "KANBAN_AGENT_RUNTIME_DATABASE_URL",
    "KB_AGENT_RUNTIME_DATABASE_URL",
    "DATABASE_URL",
    "KANBAN_VALKEY_ACL_FILE",
    "KANBAN_VALKEY_HOST",
    "KANBAN_VALKEY_PORT",
    "KANBAN_VALKEY_DB",
    "KANBAN_VALKEY_TLS",
    "KANBAN_VALKEY_URL",
    "PGPASSWORD",
)


def _secret() -> str:
    """Return a fresh random secret built at runtime (no literals for scanners)."""
    return base64.urlsafe_b64encode(os.urandom(18)).decode("ascii")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write(path: Path, content: bytes | str) -> str:
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    path.chmod(0o600)
    return str(path)


def test_read_secret_file_strips_only_trailing_newlines(tmp_path: Path) -> None:
    """Read secret file strips only trailing newlines."""
    secret = _secret()
    assert read_secret_file(_write(tmp_path / "s", secret + "\r\n"), label="X") == secret
    assert read_secret_file(_write(tmp_path / "t", secret + " \n"), label="X") == secret + " "


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        (b"", "empty"),
        (b"\n", "empty"),
        (b"\xff\xfe", "UTF-8"),
        (b"a\nb", "single line"),
        (b"a\x00b", "single line"),
        (b"x" * 4097, "exceeds"),
    ],
)
def test_read_secret_file_rejects_bad_content(
    tmp_path: Path, content: bytes, fragment: str
) -> None:
    """Read secret file rejects bad content."""
    with pytest.raises(SecretFileError, match=fragment) as exc:
        read_secret_file(_write(tmp_path / "s", content), label="PW_FILE")
    assert "PW_FILE" in str(exc.value)
    assert exc.value.__cause__ is None


def test_read_secret_file_allows_exact_limit_and_multiline_flag(tmp_path: Path) -> None:
    """Read secret file allows exact limit and multiline flag."""
    assert len(read_secret_file(_write(tmp_path / "s", b"x" * 4096), label="X")) == 4096
    assert read_secret_file(_write(tmp_path / "m", "a\nb\n"), label="X", single_line=False) == (
        "a\nb"
    )


def test_read_secret_file_missing_symlink_and_directory(tmp_path: Path) -> None:
    """Read secret file missing symlink and directory."""
    with pytest.raises(SecretFileError, match="ENOENT"):
        read_secret_file(tmp_path / "absent", label="X")
    target = tmp_path / "real"
    target.write_text("abc")
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(SecretFileError, match="ELOOP"):
        read_secret_file(link, label="X")
    with pytest.raises(SecretFileError, match="regular file"):
        read_secret_file(tmp_path, label="X")


def test_read_secret_file_oversize_detected_during_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read secret file oversize detected during read."""
    path = _write(tmp_path / "s", b"abc")
    real_fstat = os.fstat

    def lying_fstat(fd: int) -> os.stat_result:
        st = real_fstat(fd)
        return os.stat_result((st.st_mode, *tuple(st)[1:6], 1, *tuple(st)[7:]))

    monkeypatch.setattr(os, "fstat", lying_fstat)
    with pytest.raises(SecretFileError, match="exceeds"):
        read_secret_file(path, label="X", max_bytes=2)


def test_read_secret_file_read_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read secret file read error."""
    path = _write(tmp_path / "s", b"abc")

    def boom(_fd: int, _n: int) -> bytes:
        raise OSError(5, "io")

    monkeypatch.setattr(os, "read", boom)
    with pytest.raises(SecretFileError, match="read failed"):
        read_secret_file(path, label="X")


def test_tcp_dsn_none_without_host() -> None:
    """Tcp dsn none without host."""
    assert resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=("A",)) is None


def test_tcp_dsn_assembles_and_quotes_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tcp dsn assembles and quotes password."""
    password = _secret() + "@:/ #%"
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PORT", "6432")
    monkeypatch.setenv("KANBAN_DB_NAME", "db1")
    monkeypatch.setenv("KANBAN_DB_USER", "svc")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", _write(tmp_path / "p", password + "\n"))
    dsn = resolve_tcp_dsn_from_password_file(
        default_user="u", password_file_envs=("NOPE", "KANBAN_DB_PASSWORD_FILE")
    )
    assert dsn is not None
    url = make_url(dsn)
    assert (url.host, url.port, url.database, url.username) == ("pg", 6432, "db1", "svc")
    assert url.password == password
    assert url.drivername == "postgresql+asyncpg"


def test_tcp_dsn_defaults_fallback_env_and_passwordless(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tcp dsn defaults fallback env and passwordless."""
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    dsn = resolve_tcp_dsn_from_password_file(default_user="dflt", password_file_envs=())
    assert dsn is not None
    url = make_url(dsn)
    assert (url.port, url.database, url.username, url.password) == (5432, "kanban", "dflt", None)

    fallback = _secret()
    monkeypatch.setenv("KANBAN_DB_PASSWORD", fallback)
    dsn = resolve_tcp_dsn_from_password_file(
        default_user="dflt",
        password_file_envs=("KANBAN_DB_PASSWORD_FILE",),
        fallback_password_envs=("MISSING", "KANBAN_DB_PASSWORD"),
    )
    assert dsn is not None
    assert make_url(dsn).password == fallback


@pytest.mark.parametrize("bad", ["abc", "0", "65536", "-1", "\u0663"])
def test_tcp_dsn_rejects_bad_port(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    """Tcp dsn rejects bad port."""
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PORT", bad)
    with pytest.raises(ValueError, match="KANBAN_DB_PORT"):
        resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=())


def test_tcp_dsn_unreadable_pointer_fails_closed_without_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tcp dsn unreadable pointer fails closed without leak."""
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(tmp_path / "missing"))
    with pytest.raises(SecretFileError, match="KANBAN_DB_PASSWORD_FILE"):
        resolve_tcp_dsn_from_password_file(
            default_user="u", password_file_envs=("KANBAN_DB_PASSWORD_FILE",)
        )


def test_relay_dsn_prefers_relay_file_then_db_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relay dsn prefers relay file then db file."""
    relay_pw, db_pw = _secret(), _secret()
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", _write(tmp_path / "d", db_pw))
    assert make_url(resolve_relay_database_dsn()).password == db_pw
    assert make_url(resolve_relay_database_dsn()).username == "kanban_relay"
    monkeypatch.setenv("KANBAN_RELAY_PASSWORD_FILE", _write(tmp_path / "r", relay_pw))
    assert make_url(resolve_relay_database_dsn()).password == relay_pw


def test_relay_dsn_legacy_env_password_and_explicit_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """Relay dsn legacy env password and explicit url."""
    legacy = _secret()
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_RELAY_PASSWORD", legacy)
    assert make_url(resolve_relay_database_dsn()).password == legacy
    monkeypatch.setenv("KANBAN_RELAY_DATABASE_URL", "postgresql+asyncpg://x@h/d")
    assert resolve_relay_database_dsn() == "postgresql+asyncpg://x@h/d"


def _acl(tmp_path: Path, content: str) -> str:
    return _write(tmp_path / "acl", content)


def test_valkey_none_without_pointer() -> None:
    """Valkey none without pointer."""
    assert resolve_valkey_url_from_acl_file() is None
    assert resolve_relay_valkey_url() is None


def test_valkey_user_password_form_quotes_and_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valkey user password form quotes and defaults."""
    password = _secret() + ":@/ ?#%"
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, f"# c\n\nkanban app:{password}\n"))
    url = resolve_valkey_url_from_acl_file()
    assert url is not None
    assert url.startswith("redis://kanban%20app:")
    assert url.endswith("@valkey:6379/0")
    parsed = urlparse(url)
    assert unquote(parsed.password or "") == password
    assert unquote(parsed.username or "") == "kanban app"
    assert resolve_relay_valkey_url() == url


def test_valkey_acl_syntax_tls_host_port_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valkey acl syntax tls host port db."""
    password = _secret()
    monkeypatch.setenv(
        "KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, f"user kanban on >{password} ~* +@all\n")
    )
    monkeypatch.setenv("KANBAN_VALKEY_HOST", "::1")
    monkeypatch.setenv("KANBAN_VALKEY_PORT", "6380")
    monkeypatch.setenv("KANBAN_VALKEY_DB", "3")
    monkeypatch.setenv("KANBAN_VALKEY_TLS", "TRUE")
    url = resolve_valkey_url_from_acl_file()
    assert url == f"rediss://kanban:{password.replace('=', '%3D')}@[::1]:6380/3"


def test_relay_valkey_explicit_url_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relay valkey explicit url wins."""
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, "u:p"))
    monkeypatch.setenv("KANBAN_VALKEY_URL", " redis://explicit:6379/0 ")
    assert resolve_relay_valkey_url() == "redis://explicit:6379/0"


@pytest.mark.parametrize(
    "content",
    ["# only comment\n", "nocolon", ":pw", "user:", "user kanban on nopass", "user", "a:b\x01c"],
)
def test_valkey_rejects_bad_acl_without_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    """Valkey rejects bad acl without leak."""
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, content))
    with pytest.raises(SecretFileError) as exc:
        resolve_valkey_url_from_acl_file()
    assert "KANBAN_VALKEY_ACL_FILE" in str(exc.value)
    assert content.strip() not in str(exc.value) or len(content.strip()) < 6


@pytest.mark.parametrize(
    ("var", "value", "fragment"),
    [
        ("KANBAN_VALKEY_HOST", "evil/host", "HOST"),
        ("KANBAN_VALKEY_HOST", "a@b", "HOST"),
        ("KANBAN_VALKEY_HOST", "a\x01b", "HOST"),
        ("KANBAN_VALKEY_PORT", "x", "PORT"),
        ("KANBAN_VALKEY_DB", "x", "DB"),
        ("KANBAN_VALKEY_DB", "70000", "DB"),
    ],
)
def test_valkey_rejects_bad_connection_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, var: str, value: str, fragment: str
) -> None:
    """Valkey rejects bad connection env."""
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, "u:p"))
    monkeypatch.setenv(var, value)
    with pytest.raises(ValueError, match=fragment):
        resolve_valkey_url_from_acl_file()


def test_migrations_env_assembles_dsn_from_password_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migrations env assembles dsn from password file."""
    password = _secret()
    monkeypatch.delenv("KANBAN_MIGRATOR_DATABASE_URL", raising=False)
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_MIGRATOR_PASSWORD_FILE", _write(tmp_path / "m", password))
    captured: dict[str, str] = {}

    def fake_engine(configuration: dict[str, str], **_kwargs: object) -> NoReturn:
        captured.update(configuration)
        msg = "stop"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        migrations_env,
        "config",
        SimpleNamespace(config_ini_section="alembic", get_section=lambda _name: {}),
    )
    monkeypatch.setattr(migrations_env, "async_engine_from_config", fake_engine)
    with pytest.raises(RuntimeError, match="stop"):
        asyncio.run(migrations_env.run_async_migrations())
    url = make_url(captured["sqlalchemy.url"])
    assert (url.username, url.host, url.password) == ("kanban_migrator", "pg", password)


def test_relay_dsn_falls_back_to_socket_resolution_without_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without KANBAN_DB_HOST the relay keeps the Unix-socket resolution path."""
    monkeypatch.setenv("KB_TEST_PGHOST", "/var/run/kb-test")
    url = make_url(resolve_relay_database_dsn())
    assert url.username == "kanban_relay"
    assert url.query["host"] == "/var/run/kb-test"


@pytest.mark.asyncio
async def test_relay_main_wires_valkey_client_from_acl_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """relay.main() wires resolve_relay_valkey_url() into RespValkeyStreamClient + ValkeyBroker."""
    from unittest.mock import AsyncMock, MagicMock  # noqa: PLC0415

    from database.outbox import relay as relay_mod  # noqa: PLC0415

    acl_pw = _secret()
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", _acl(tmp_path, f"user default on >{acl_pw} ~*\n"))
    monkeypatch.setenv(
        "KANBAN_RELAY_DATABASE_URL", "postgresql+asyncpg://kanban_relay@localhost/db"
    )

    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_broker = MagicMock()
    mock_broker.close = AsyncMock()
    mock_vk_client = MagicMock()
    mock_vk_client.close = AsyncMock()
    mock_relay = MagicMock()
    mock_relay.run_until_stopped = AsyncMock()

    monkeypatch.setattr(relay_mod, "create_async_engine", lambda _dsn: mock_engine)
    captured_client_urls: list[str] = []

    def _fake_vk_client(url: str) -> MagicMock:
        captured_client_urls.append(url)
        return mock_vk_client

    captured_broker_args: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def _fake_build_broker(*args: object, **kwargs: object) -> MagicMock:
        captured_broker_args.append((args, kwargs))
        return mock_broker

    monkeypatch.setattr(relay_mod, "RespValkeyStreamClient", _fake_vk_client)
    monkeypatch.setattr(relay_mod, "build_realtime_broker", _fake_build_broker)
    monkeypatch.setattr(relay_mod, "OutboxRelay", lambda **_kw: mock_relay)

    stop_event = asyncio.Event()
    stop_event.set()
    await relay_mod.main(stop_event=stop_event)

    assert len(captured_client_urls) == 1
    assert captured_client_urls[0].startswith("redis://default:")
    assert captured_broker_args[0][0] == ("production",)
    assert captured_broker_args[0][1]["valkey_client"] is mock_vk_client
    assert captured_broker_args[0][1]["require_valkey"] is True
    mock_broker.close.assert_awaited_once()
    mock_vk_client.close.assert_awaited_once()
    mock_engine.dispose.assert_awaited_once()


def test_agent_runtime_dsn_resolution_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify resolve_agent_runtime_database_dsn isolation and *_FILE secret loading."""
    # 1. Never falls back to kanban_app DATABASE_URL / KANBAN_DB_PASSWORD_FILE
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app:secret@pg:5432/kanban")
    monkeypatch.setenv("KANBAN_DB_USER", "kanban_app")
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", _write(tmp_path / "app_pw", _secret()))
    assert resolve_agent_runtime_database_dsn() is None

    # 2. Explicit KANBAN_AGENT_RUNTIME_DATABASE_URL and KB_AGENT_RUNTIME_DATABASE_URL alias
    monkeypatch.setenv(
        "KB_AGENT_RUNTIME_DATABASE_URL",
        "postgresql+asyncpg://kanban_agent_runtime:pw1@pg:5432/kanban",
    )
    assert (
        resolve_agent_runtime_database_dsn()
        == "postgresql+asyncpg://kanban_agent_runtime:pw1@pg:5432/kanban"
    )
    monkeypatch.delenv("KB_AGENT_RUNTIME_DATABASE_URL", raising=False)

    monkeypatch.setenv(
        "KANBAN_AGENT_RUNTIME_DATABASE_URL",
        " postgresql+asyncpg://kanban_agent_runtime:pw2@pg:5432/kanban ",
    )
    assert (
        resolve_agent_runtime_database_dsn()
        == "postgresql+asyncpg://kanban_agent_runtime:pw2@pg:5432/kanban"
    )
    monkeypatch.delenv("KANBAN_AGENT_RUNTIME_DATABASE_URL", raising=False)

    # 3. TCP host + KANBAN_AGENT_RUNTIME_PASSWORD_FILE + custom user
    rt_pw = f"{_secret()}@#%"
    rt_pw_file = _write(tmp_path / "rt_pw", f"{rt_pw}\n")
    monkeypatch.setenv("KANBAN_AGENT_RUNTIME_PASSWORD_FILE", rt_pw_file)
    monkeypatch.setenv("KANBAN_AGENT_RUNTIME_DB_USER", "kanban_agent_runtime_custom")
    tcp_dsn = resolve_agent_runtime_database_dsn()
    assert tcp_dsn is not None
    parsed_tcp = make_url(tcp_dsn)
    assert parsed_tcp.username == "kanban_agent_runtime_custom"
    assert parsed_tcp.password == rt_pw
    assert parsed_tcp.host == "pg"

    # 4. Unix socket resolution when KANBAN_DB_HOST is unset
    monkeypatch.delenv("KANBAN_DB_HOST", raising=False)
    monkeypatch.delenv("KANBAN_AGENT_RUNTIME_DB_USER", raising=False)
    monkeypatch.setenv("KB_TEST_PGHOST", "/var/run/kb-rt")
    sock_dsn = resolve_agent_runtime_database_dsn()
    assert sock_dsn is not None
    parsed_sock = make_url(sock_dsn)
    assert parsed_sock.username == "kanban_agent_runtime"
    assert parsed_sock.password == rt_pw
    assert parsed_sock.query["host"] == "/var/run/kb-rt"

    # 5. Symlink or missing password file fails closed with SecretFileError
    link_path = tmp_path / "rt_link"
    link_path.symlink_to(tmp_path / "rt_pw")
    monkeypatch.setenv("KANBAN_AGENT_RUNTIME_PASSWORD_FILE", str(link_path))
    with pytest.raises(SecretFileError):
        resolve_agent_runtime_database_dsn()

    monkeypatch.setenv("KANBAN_AGENT_RUNTIME_PASSWORD_FILE", str(tmp_path / "missing_rt_pw"))
    with pytest.raises(SecretFileError):
        resolve_agent_runtime_database_dsn()
