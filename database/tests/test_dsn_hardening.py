# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening regression tests for database.dsn secret permissions and DSN validation."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from database.dsn import (
    SecretFileError,
    build_asyncpg_socket_dsn,
    build_asyncpg_tcp_dsn,
    read_secret_file,
    resolve_cli_database_dsn,
    resolve_socket_dir,
    resolve_tcp_dsn_from_password_file,
    resolve_valkey_url_from_acl_file,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("good_mode", [0o600, 0o400])
def test_read_secret_file_allows_0600_and_0400(tmp_path: Path, good_mode: int) -> None:
    """Secret files with mode 0600 or 0400 are accepted."""
    secret_path = tmp_path / "sec"
    secret_path.write_text("my-secret\n", encoding="utf-8")
    secret_path.chmod(good_mode)
    try:
        assert read_secret_file(secret_path, label="SEC_FILE") == "my-secret"
    finally:
        secret_path.chmod(0o600)


@pytest.mark.parametrize("bad_mode", [0o644, 0o640, 0o660, 0o666, 0o700, 0o755])
def test_read_secret_file_rejects_permissive_modes(tmp_path: Path, bad_mode: int) -> None:
    """Secret files looser than 0600/0400 or executable fail closed."""
    secret_path = tmp_path / "sec"
    secret_path.write_text("my-secret\n", encoding="utf-8")
    secret_path.chmod(bad_mode)
    with pytest.raises(SecretFileError, match="0600 or 0400"):
        read_secret_file(secret_path, label="SEC_FILE")


def test_read_secret_file_uid_checks_for_root_and_nonroot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """st_uid enforces root-owned-only for root and self-or-root for non-root."""
    secret_path = tmp_path / "sec"
    secret_path.write_text("my-secret\n", encoding="utf-8")
    secret_path.chmod(0o600)
    real_fstat = os.fstat

    def _fstat_with_uid(uid: int) -> object:
        def _fake(fd: int) -> os.stat_result:
            st = real_fstat(fd)
            return os.stat_result((*tuple(st)[:4], uid, *tuple(st)[5:]))

        return _fake

    # Non-root process rejects foreign UID, accepts UID 0
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    monkeypatch.setattr(os, "fstat", _fstat_with_uid(2000))
    with pytest.raises(SecretFileError, match="owner UID"):
        read_secret_file(secret_path, label="SEC_FILE")

    monkeypatch.setattr(os, "fstat", _fstat_with_uid(0))
    assert read_secret_file(secret_path, label="SEC_FILE") == "my-secret"

    # Root process rejects non-root owner UID
    monkeypatch.setattr(os, "getuid", lambda: 0)
    monkeypatch.setattr(os, "fstat", _fstat_with_uid(1000))
    with pytest.raises(SecretFileError, match="root"):
        read_secret_file(secret_path, label="SEC_FILE")

    monkeypatch.setattr(os, "fstat", _fstat_with_uid(0))
    assert read_secret_file(secret_path, label="SEC_FILE") == "my-secret"


def test_read_secret_file_rejects_symlink_ancestor_and_world_writable_dir(
    tmp_path: Path,
) -> None:
    """Ancestor O_NOFOLLOW rejects symlinked parent dirs and world-writable non-sticky dirs."""
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir(mode=0o700)
    secret = real_dir / "sec"
    secret.write_text("top-secret\n", encoding="utf-8")
    secret.chmod(0o600)

    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(SecretFileError, match="ELOOP"):
        read_secret_file(link_dir / "sec", label="SEC_FILE")

    # Non-sticky world-writable parent directory rejected
    ww_dir = tmp_path / "ww_dir"
    ww_dir.mkdir()
    ww_dir.chmod(0o777)
    ww_sec = ww_dir / "sec"
    ww_sec.write_text("secret\n", encoding="utf-8")
    ww_sec.chmod(0o600)
    try:
        with pytest.raises(SecretFileError, match="world-writable"):
            read_secret_file(ww_sec, label="SEC_FILE")
    finally:
        ww_dir.chmod(0o700)

    # NUL byte rejected even with single_line=False
    nul_sec = real_dir / "nul"
    nul_sec.write_bytes(b"user:pass\x00word\n")
    nul_sec.chmod(0o600)
    with pytest.raises(SecretFileError, match="NUL"):
        read_secret_file(nul_sec, label="SEC_FILE", single_line=False)


@pytest.mark.parametrize(
    "bad_host",
    [
        "evil.com:6379",
        "[::1]:6379",
        "[::1",
        "::1]",
        "[not-ipv6]",
        "valkey\tbad",
        "valkey\x85",
        "bad%host",
        "-leading-dash",
        "bad..host",
    ],
)
def test_valkey_host_rejects_port_smuggling_and_malformed_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_host: str
) -> None:
    """KANBAN_VALKEY_HOST rejects port smuggling, broken brackets, and invalid hosts."""
    acl = tmp_path / "acl"
    acl.write_text("u:p\n", encoding="utf-8")
    acl.chmod(0o600)
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", str(acl))
    monkeypatch.setenv("KANBAN_VALKEY_HOST", bad_host)
    with pytest.raises(ValueError, match="KANBAN_VALKEY_HOST"):
        resolve_valkey_url_from_acl_file()


def test_valkey_host_accepts_ipv4_bracketed_ipv6_and_hostname(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KANBAN_VALKEY_HOST accepts IPv4, bracketed/raw IPv6, and DNS hostnames."""
    acl = tmp_path / "acl"
    acl.write_text("u:p\n", encoding="utf-8")
    acl.chmod(0o600)
    monkeypatch.setenv("KANBAN_VALKEY_ACL_FILE", str(acl))

    monkeypatch.setenv("KANBAN_VALKEY_HOST", "127.0.0.1")
    assert "@127.0.0.1:6379/0" in (resolve_valkey_url_from_acl_file() or "")

    monkeypatch.setenv("KANBAN_VALKEY_HOST", "[::1]")
    assert "@[::1]:6379/0" in (resolve_valkey_url_from_acl_file() or "")

    monkeypatch.setenv("KANBAN_VALKEY_HOST", "valkey-primary.internal")
    assert "@valkey-primary.internal:6379/0" in (resolve_valkey_url_from_acl_file() or "")


def test_dsn_builders_and_resolvers_reject_control_chars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All DSN builders and resolvers reject ASCII and C1 control characters."""
    with pytest.raises(ValueError, match="control"):
        build_asyncpg_socket_dsn("db\n", username="u", socket_dir="/run/kanban")
    with pytest.raises(ValueError, match="control"):
        build_asyncpg_socket_dsn("db", username="u\x00", socket_dir="/run/kanban")
    with pytest.raises(ValueError, match="control"):
        build_asyncpg_socket_dsn("db", username="u", socket_dir="/run/kanban\x85")
    with pytest.raises(ValueError, match="control"):
        build_asyncpg_socket_dsn(
            "db",
            username="u",
            socket_dir="/run/kanban",
            password="p\r",  # noqa: S106
        )

    with pytest.raises(ValueError, match="control"):
        build_asyncpg_tcp_dsn("db", username="u", host="pg\x07", port=5432)
    with pytest.raises(ValueError, match="port"):
        build_asyncpg_tcp_dsn("db", username="u", host="pg", port=0)

    monkeypatch.setenv("KB_TEST_PGHOST", "/run/pg\x01")
    with pytest.raises(ValueError, match="control"):
        resolve_socket_dir()
    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)

    monkeypatch.setenv("EXPLICIT_DSN", "postgresql+asyncpg://u@h/d\n")
    with pytest.raises(ValueError, match="control"):
        resolve_cli_database_dsn(
            env_keys=("EXPLICIT_DSN",),
            default_user_env=(),
            default_user="u",
            default_db_env=(),
            default_db="d",
        )
    monkeypatch.delenv("EXPLICIT_DSN", raising=False)

    monkeypatch.setenv("KANBAN_DB_HOST", "pg/evil")
    with pytest.raises(ValueError, match="KANBAN_DB_HOST"):
        resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=())

    for bad_host in ("pg evil", "pg\u00a0evil", "pg@evil", "pg?x", "pg#x", "pg\\evil"):
        monkeypatch.setenv("KANBAN_DB_HOST", bad_host)
        with pytest.raises(ValueError, match="KANBAN_DB_HOST"):
            resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=())

    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_DB_PASSWORD", "pw\x85bad")
    with pytest.raises(ValueError, match="control"):
        resolve_tcp_dsn_from_password_file(
            default_user="u",
            password_file_envs=(),
            fallback_password_envs=("KANBAN_DB_PASSWORD",),
        )


def test_read_secret_file_rejects_group_writable_parent_dir(tmp_path: Path) -> None:
    """Secret files under non-sticky group-writable directories (0770) fail closed."""
    gw_dir = tmp_path / "gw_dir"
    gw_dir.mkdir()
    secret_path = gw_dir / "sec"
    secret_path.write_text("my-secret\n", encoding="utf-8")
    secret_path.chmod(0o600)
    gw_dir.chmod(0o770)
    try:
        with pytest.raises(SecretFileError, match="group- or world-writable"):
            read_secret_file(secret_path, label="SEC_FILE")
    finally:
        gw_dir.chmod(0o700)


def test_round2_dsn_getuid_portability_docstring_db_host_and_unicode_newlines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KAN-906 R2: getattr getuid, docstring L58, strict KANBAN_DB_HOST, Unicode line seps."""
    import database.dsn as dsn_mod  # noqa: PLC0415

    assert "non-group/world-writable" in (dsn_mod._validate_secret_dir_fd.__doc__ or "")  # noqa: SLF001

    secret_path = tmp_path / "sec_r2"
    secret_path.write_text("ok-secret\n", encoding="utf-8")
    secret_path.chmod(0o600)

    # 1. Missing os.getuid / os.geteuid (e.g. non-POSIX runtime) handled cleanly via getattr
    with monkeypatch.context() as mp:
        mp.delattr(os, "getuid", raising=False)
        mp.delattr(os, "geteuid", raising=False)
        assert read_secret_file(secret_path, label="SEC_FILE") == "ok-secret"

    # 2. read_secret_file(..., single_line=True) rejects \x85, \u2028, and \u2029 (embedded & tail)
    for idx, sep in enumerate(("\x85", "\u2028", "\u2029")):
        for payload in (f"part1{sep}part2", f"trailing{sep}"):
            bad_sec = tmp_path / f"uni_sep_{idx}_{len(payload)}"
            bad_sec.write_text(payload, encoding="utf-8")
            bad_sec.chmod(0o600)
            with pytest.raises(SecretFileError, match="single line"):
                read_secret_file(bad_sec, label="SEC_FILE", single_line=True)

    # 3. Strict KANBAN_DB_HOST & build_asyncpg_tcp_dsn reject :port smuggling, %, and bad hosts
    for bad_db_host in (
        "evil.com:5432",
        "127.0.0.1:5432",
        "[::1]:5432",
        "[::1",
        "::1]",
        "[not-ipv6]",
        "127.0.0.1%lo0",
        "pg%2fevil",
        "-leading-dash",
        "bad..host",
        "bad_host",
    ):
        monkeypatch.setenv("KANBAN_DB_HOST", bad_db_host)
        with pytest.raises(ValueError, match="KANBAN_DB_HOST"):
            resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=())
        with pytest.raises(ValueError, match="host"):
            build_asyncpg_tcp_dsn("kanban", username="u", host=bad_db_host, port=5432)

    with pytest.raises(ValueError, match="host"):
        build_asyncpg_tcp_dsn("kanban", username="u", host="   ", port=5432)

    # Valid IPv4, bracketed IPv6, raw IPv6, and DNS hostnames render valid single-bracket URLs
    for valid_host, expected_fragment in (
        ("127.0.0.1", "@127.0.0.1:5432/kanban"),
        ("[::1]", "@[::1]:5432/kanban"),
        ("::1", "@[::1]:5432/kanban"),
        ("postgres-primary.internal", "@postgres-primary.internal:5432/kanban"),
    ):
        monkeypatch.setenv("KANBAN_DB_HOST", valid_host)
        dsn = resolve_tcp_dsn_from_password_file(default_user="u", password_file_envs=())
        assert dsn is not None
        assert expected_fragment in dsn
        assert "[[" not in dsn
