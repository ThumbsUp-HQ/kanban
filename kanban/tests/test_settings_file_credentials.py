# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Settings assembly of database_url and valkey_url from *_FILE secret pointers."""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.engine import make_url

from database.dsn import SecretFileError
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

_ENV_KEYS = (
    "KANBAN_DATABASE_URL",
    "KB_DATABASE_URL",
    "DATABASE_URL",
    "VALKEY_URL",
    "KANBAN_VALKEY_URL",
    "KB_VALKEY_URL",
    "KANBAN_DB_HOST",
    "KANBAN_DB_PORT",
    "KANBAN_DB_NAME",
    "KANBAN_DB_USER",
    "KANBAN_DB_PASSWORD_FILE",
    "KANBAN_VALKEY_ACL_FILE",
    "KANBAN_VALKEY_HOST",
    "KANBAN_VALKEY_PORT",
    "KANBAN_VALKEY_DB",
    "KANBAN_VALKEY_TLS",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clean env."""
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _secret() -> str:
    """Secret."""
    return base64.urlsafe_b64encode(os.urandom(18)).decode("ascii")


def test_database_url_from_password_file_hidden_from_repr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Database url from password file hidden from repr."""
    password = _secret()
    pw_file = tmp_path / "pw"
    pw_file.write_text(password + "\n")
    pw_file.chmod(0o600)
    monkeypatch.setenv("KANBAN_DB_HOST", "postgres")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(pw_file))
    settings = Settings()
    assert settings.database_url is not None
    url = make_url(settings.database_url)
    assert (url.host, url.username, url.database, url.password) == (
        "postgres",
        "kanban_app",
        "kanban",
        password,
    )
    assert password not in repr(settings)
    assert password not in str(settings)


def test_explicit_database_url_wins_over_password_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit database url wins over password file."""
    pw_file = tmp_path / "pw"
    pw_file.write_text(_secret())
    pw_file.chmod(0o600)
    monkeypatch.setenv("KANBAN_DB_HOST", "postgres")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(pw_file))
    monkeypatch.setenv("KANBAN_DATABASE_URL", "postgresql+asyncpg://u@h/d")
    assert Settings().database_url == "postgresql+asyncpg://u@h/d"


def test_password_file_without_host_leaves_database_url_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password file without host leaves database url unset."""
    pw_file = tmp_path / "pw"
    pw_file.write_text(_secret())
    pw_file.chmod(0o600)
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(pw_file))
    assert Settings().database_url is None


def test_unreadable_password_file_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unreadable password file fails closed."""
    monkeypatch.setenv("KANBAN_DB_HOST", "postgres")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(tmp_path / "missing"))
    with pytest.raises(SecretFileError, match="KANBAN_DB_PASSWORD_FILE"):
        Settings()


def test_valkey_url_from_acl_file_hidden_from_repr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valkey url from acl file hidden from repr."""
    password = _secret()
    acl = tmp_path / "acl"
    acl.write_text(f"kanban:{password}\n")
    acl.chmod(0o600)
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", str(acl))
    settings = Settings()
    assert settings.valkey_url is not None
    assert settings.valkey_url.startswith("redis://kanban:")
    assert "@valkey:6379/0" in settings.valkey_url
    assert password not in repr(settings)


def test_explicit_valkey_url_wins_over_acl_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit valkey url wins over acl file."""
    acl = tmp_path / "acl"
    acl.write_text("u:p")
    acl.chmod(0o600)
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", str(acl))
    monkeypatch.setenv("KANBAN_VALKEY_URL", "redis://explicit:6379/1")
    assert Settings().valkey_url == "redis://explicit:6379/1"
