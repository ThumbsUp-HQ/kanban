# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security hardening tests for SEC-OPSIO-011 (KAN-643).

Covers:
1. Authorized Happy-Path Non-Regression (Positive) across export_service.py, cli/ops.py, cli/ctl.py.
2. Exploit/Bypass Closure (SEC-OPSIO-011 Negative Security Invariant):
   - DB password redacted in export_service.run_pg_dump logs and cli/ops._handle_restore output
   - Password-bearing --db-url / --target-db-url in argv rejected with exit code 2
   - Symlink (O_NOFOLLOW + fstat) and non-0600 --passphrase-file / KB_BACKUP_PASSPHRASE_FILE
   - load_ctl_keyring defaults to STOR-06 resolve_keyring_path() instead of /etc/kanban/keys.json
3. Environment & Mode Compatibility Parity.
4. Resource, Concurrency & Boundary Limits (>=95% coverage on touched modules).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import concurrent.futures
import errno
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.cli.ctl import load_ctl_keyring
from kanban.cli.ctl import main as ctl_main
from kanban.cli.ops import (
    MAX_SECRET_FILE_BYTES,
    _handle_backup_create,
    _handle_backup_verify,
    _handle_promote_compose,
    _handle_restore,
    _read_strict_secret_file,
    _resolve_fallback_key_source,
    _resolve_key_source,
    _sanitize_error_text,
    _validate_restore_args,
    check_forbidden_secret_args,
    has_database_url_password,
)
from kanban.cli.ops import main as ops_main
from kanban.ops.backup_crypto import BackupIntegrityError, PassphraseKeySource, RawKeySource
from kanban.ops.backup_service import BackupError, RestoreError, TargetDatabaseNotEmptyError
from kanban.security.keys import KeyMaterialError
from kanban.standalone.export_service import (
    BackupError as ExportBackupError,
)
from kanban.standalone.export_service import (
    RestoreError as ExportRestoreError,
)
from kanban.standalone.export_service import (
    decrypt_backup,
    encrypt_backup,
    generate_compose_export,
    get_standalone_status,
    redact_database_url,
    run_pg_dump,
)
from kanban.storage_contracts import CANONICAL_KEYRING_PATH, resolve_keyring_path


def _b64url(raw: bytes) -> str:
    """Encode raw bytes as unpadded base64url string."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _write_keyring_json(path: Path, mode: int = 0o600) -> Path:
    """Write a valid STOR-06 keyring JSON file with the requested permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "MASTER_KEK": _b64url(b"m" * 32),
        "KB_AUTH_PEPPER": _b64url(b"p" * 32),
        "SESSION_HMAC_KEY": _b64url(b"s" * 32),
        "MASTER_KEK_KID": "kek-v1",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(mode)
    return path


def _write_secret_file(path: Path, content: str, mode: int = 0o600) -> Path:
    """Write a secret file with explicit POSIX mode bits."""
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_category1_happy_path_passphrase_file_and_env_db_url_ops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Authorized 0600/0400 passphrase files, passwordless argv, and env DB URLs succeed."""
    pass_file_0600 = _write_secret_file(tmp_path / "pass600.txt", "correct-horse-battery\n", 0o600)
    pass_file_0400 = _write_secret_file(tmp_path / "pass400.txt", "readonly-passphrase\n", 0o400)
    archive = tmp_path / "backup.kbbak"
    archive.write_bytes(b"archive-bytes")
    db_url_file = _write_secret_file(
        tmp_path / "dburl.txt",
        "postgresql://kanban_migrator:FileSecretPw99@db.internal:5432/kanban\n",
        0o600,
    )

    assert isinstance(_resolve_key_source(None, str(pass_file_0600)), PassphraseKeySource)
    assert isinstance(_resolve_key_source(None, str(pass_file_0400)), PassphraseKeySource)

    # Passwordless --db-url in argv is accepted
    assert not check_forbidden_secret_args(
        ["backup", "create", "--db-url", "postgresql://postgres@/kanban?host=/var/run/postgresql"]
    )

    mock_summary = SimpleNamespace(
        archive_path=archive,
        size_bytes=128,
        duration_seconds=0.15,
        manifest=SimpleNamespace(
            alembic_revision="p4_99_head",
            format_version=1,
            created_at="2026-12-13T00:00:00Z",
            sha256_pgdump="abcd" * 16,
            includes_keyring_secrets=True,
        ),
    )
    with patch("kanban.cli.ops.create_backup", return_value=mock_summary) as mock_create:
        rc = ops_main(
            [
                "backup",
                "create",
                "--out",
                str(archive),
                "--db-url-file",
                str(db_url_file),
                "--passphrase-file",
                str(pass_file_0600),
            ]
        )
    assert rc == 0
    assert mock_create.call_args.kwargs["db_url"].endswith("@db.internal:5432/kanban")

    # Verify backup subcommand succeeds with 0600 passphrase file
    with patch("kanban.cli.ops.verify_backup", return_value=mock_summary.manifest):
        rc_verify = ops_main(
            [
                "backup",
                "verify",
                "--in",
                str(archive),
                "--passphrase-file",
                str(pass_file_0400),
            ]
        )
    assert rc_verify == 0

    # Restore via TARGET_DATABASE_URL in env succeeds and redacts password in stdout
    monkeypatch.setenv(
        "TARGET_DATABASE_URL",
        "postgresql://postgres:EnvSecretPass42@pg.internal:5432/kanban",
    )
    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(pass_file_0600))
    mock_report = SimpleNamespace(
        workspaces_verified=2,
        links_audited=10,
        secrets_restored=True,
        duration_seconds=0.42,
    )
    with patch("kanban.cli.ops.restore_backup", return_value=mock_report):
        rc_restore = ctl_main(["restore", "--in", str(archive), "--confirm-overwrite"])
    assert rc_restore == 0
    out = capsys.readouterr().out
    assert "Restore PASSED into postgresql://postgres:***@pg.internal:5432/kanban" in out
    assert "EnvSecretPass42" not in out


def test_category1_happy_path_ctl_keyring_and_export_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """load_ctl_keyring resolves STOR-06 defaults and export_service encrypts/decrypts."""
    data_dir = tmp_path / "kanban_data"
    kr = _write_keyring_json(data_dir / "secrets" / "keyring.json", mode=0o600)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))

    km = load_ctl_keyring()
    assert km.master_kek == b"m" * 32
    assert resolve_keyring_path() == kr

    # Explicit override also works
    explicit_kr = _write_keyring_json(tmp_path / "explicit.json", mode=0o400)
    assert load_ctl_keyring(explicit_kr).auth_pepper == b"p" * 32

    # Encrypt / decrypt .kbkp with passphrase and master_kek
    payload = b"PGDMP_TEST_BYTES"
    test_secret = "strong-passphrase"
    enc_pass = encrypt_backup(payload, passphrase=test_secret)
    assert decrypt_backup(enc_pass, passphrase=test_secret) == payload
    enc_kek = encrypt_backup(payload, master_kek=b"k" * 32)
    assert decrypt_backup(enc_kek, master_kek=b"k" * 32) == payload

    # Runbook in compose export does not pass password-bearing --target-db-url in argv
    bundle = generate_compose_export()
    assert '--target-db-url "postgresql://postgres:${POSTGRES_PASSWORD}' not in (
        bundle.migration_steps_markdown
    )
    assert 'TARGET_DATABASE_URL="postgresql://postgres:${POSTGRES_PASSWORD}' in (
        bundle.migration_steps_markdown
    )


# ---------------------------------------------------------------------------
# Category 2: Exploit/Bypass Closure (SEC-OPSIO-011 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category2_run_pg_dump_redacts_password_in_warning_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Malformed password-bearing database_url must never leak plaintext password to logs."""
    secret_pw = "SuperSecretPgDumpPw_9911!"
    malformed_url = f"postgresql://kanban_migrator:{secret_pw}@db.example:badport/kanban"

    with (
        patch("asyncio.create_subprocess_exec") as mock_exec,
        caplog.at_level(logging.WARNING),
    ):
        proc_mock = AsyncMock()
        proc_mock.communicate = AsyncMock(return_value=(b"DUMP", b""))
        proc_mock.returncode = 0
        mock_exec.return_value = proc_mock

        res = await run_pg_dump(pg_dump_bin="pg_dump", database_url=malformed_url)
        assert res == b"DUMP"

    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Could not parse database_url for pg_dump" in full_log
    assert "***" in full_log
    assert secret_pw not in full_log


def test_category2_handle_restore_redacts_password_from_stdout_and_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """_handle_restore never prints DB passwords in stdout or error messages."""
    archive = tmp_path / "restore.kbbak"
    archive.write_bytes(b"kbbak")
    pass_file = _write_secret_file(tmp_path / "p.txt", "my-pass", 0o600)
    secret_pw = "RestoreSecretPw_7722!"
    target_url = f"postgresql://postgres:{secret_pw}@10.0.0.5:5432/kanban"
    monkeypatch.setenv("TARGET_DATABASE_URL", target_url)

    ns = argparse.Namespace(
        in_file=str(archive),
        target_db_url=None,
        target_db_url_file=None,
        key_env=None,
        passphrase_file=str(pass_file),
        target_keyring=None,
        restore_attachments_dir=None,
        confirm_overwrite=True,
    )

    mock_report = SimpleNamespace(
        workspaces_verified=1,
        links_audited=3,
        secrets_restored=False,
        duration_seconds=0.11,
    )
    with patch("kanban.cli.ops.restore_backup", return_value=mock_report):
        assert _handle_restore(ns) == 0
    captured = capsys.readouterr()
    assert "postgresql://postgres:***@10.0.0.5:5432/kanban" in captured.out
    assert secret_pw not in captured.out

    # Error path must also redact target_db_url if embedded in exception message
    with patch(
        "kanban.cli.ops.restore_backup",
        side_effect=RestoreError(f"Connection failed for {target_url}"),
    ):
        assert _handle_restore(ns) == 2
    err_out = capsys.readouterr().err
    assert secret_pw not in err_out
    assert "***" in err_out


@pytest.mark.parametrize(
    "bad_argv",
    [
        ["backup", "create", "--db-url", "postgresql://user:Secret123@localhost:5432/kanban"],
        ["backup", "create", "--db-url=postgresql://user:Secret123@localhost:5432/kanban"],
        ["backup", "create", "--db-url", "postgresql://:Secret123@localhost:5432/kanban"],
        ["backup", "create", "--db-url", "postgresql://user:@localhost:5432/kanban"],
        [
            "backup",
            "create",
            "--db-url",
            "postgresql://user@localhost:5432/kanban?password=Secret123",
        ],
        [
            "backup",
            "create",
            "--db-url",
            "postgresql://user:Secret123@localhost:badport/kanban",
        ],
        ["restore", "--target-db-url", "postgresql://postgres:Secret123@localhost:5432/kanban"],
        ["restore", "--target-db-url=postgresql://postgres:Secret123@localhost:5432/kanban"],
        [
            "restore",
            "--target-db-url=postgresql://postgres@localhost:5432/kanban?PASSWORD=Secret123",
        ],
        ["backup", "create", "--key", "rawkey"],
        ["backup", "create", "--passphrase=rawpass"],
    ],
)
def test_category2_rejects_password_bearing_db_url_in_argv(
    bad_argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Password-bearing --db-url/--target-db-url in argv are rejected with exit code 2."""
    assert check_forbidden_secret_args(bad_argv) is True
    assert ops_main(bad_argv) == 2
    err_ops = capsys.readouterr().err
    assert "SECRET_IN_ARGV_FORBIDDEN" in err_ops
    assert "Secret123" not in err_ops

    assert ctl_main(bad_argv) == 2
    err_ctl = capsys.readouterr().err
    assert "SECRET_IN_ARGV_FORBIDDEN" in err_ctl
    assert "Secret123" not in err_ctl


def test_category2_direct_handler_rejects_password_bearing_db_url(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Direct calls to _handle_backup_create and _validate_restore_args reject argv passwords."""
    archive = tmp_path / "a.kbbak"
    archive.write_bytes(b"x")
    pass_file = _write_secret_file(tmp_path / "p.txt", "pw", 0o600)

    ns_create = argparse.Namespace(
        db_url="postgresql://u:pw@localhost/db",
        db_url_file=None,
        key_env=None,
        passphrase_file=str(pass_file),
        out=str(tmp_path / "out.kbbak"),
        keyring=None,
        attachments_dir=None,
        include_secrets=False,
    )
    assert _handle_backup_create(ns_create) == 2
    assert "SECRET_IN_ARGV_FORBIDDEN" in capsys.readouterr().err

    ns_restore = argparse.Namespace(
        in_file=str(archive),
        target_db_url="postgresql://u:pw@localhost/db",
        target_db_url_file=None,
        key_env=None,
        passphrase_file=str(pass_file),
        target_keyring=None,
        restore_attachments_dir=None,
        confirm_overwrite=True,
    )
    assert _validate_restore_args(ns_restore) == 2
    assert "SECRET_IN_ARGV_FORBIDDEN" in capsys.readouterr().err


@pytest.mark.parametrize("bad_mode", [0o644, 0o640, 0o660, 0o604, 0o606, 0o700, 0o755, 0o200])
def test_category2_passphrase_file_rejects_non_0600_and_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_mode: int,
) -> None:
    """Both --passphrase-file and KB_BACKUP_PASSPHRASE_FILE reject symlinks and permissive modes."""
    monkeypatch.delenv("KB_BACKUP_KEY", raising=False)

    bad_file = _write_secret_file(tmp_path / f"bad_{bad_mode:o}.txt", "secret-pass", bad_mode)
    with pytest.raises(
        ValueError,
        match=r"(too permissive|execute permissions|invalid|Failed to open)",
    ):
        _resolve_key_source(None, str(bad_file))

    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(bad_file))
    with pytest.raises(
        ValueError,
        match=r"(too permissive|execute permissions|invalid|Failed to open)",
    ):
        _resolve_key_source(None, None)

    # Symlink rejection (both explicit --passphrase-file and KB_BACKUP_PASSPHRASE_FILE)
    monkeypatch.delenv("KB_BACKUP_PASSPHRASE_FILE", raising=False)
    real_file = _write_secret_file(tmp_path / "real_0600.txt", "secret-pass", 0o600)
    sym_file = tmp_path / "sym_pass.txt"
    sym_file.symlink_to(real_file)

    with pytest.raises(ValueError, match="must not be a symlink"):
        _resolve_key_source(None, str(sym_file))

    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(sym_file))
    with pytest.raises(ValueError, match="must not be a symlink"):
        _resolve_key_source(None, None)

    # O_NOFOLLOW ELOOP race defense even if is_symlink() returned False
    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=OSError(errno.ELOOP, "Too many levels of symbolic links")),
        pytest.raises(ValueError, match="must not be a symlink"),
    ):
        _read_strict_secret_file(str(real_file))

    # Non-regular file (directory and FIFO) rejected via fstat
    d_path = tmp_path / "subdir"
    d_path.mkdir()
    with pytest.raises(ValueError, match="must be a regular file"):
        _read_strict_secret_file(str(d_path))

    fifo_path = tmp_path / "pass.fifo"
    os.mkfifo(fifo_path)
    fifo_path.chmod(0o600)
    with pytest.raises(ValueError, match="must be a regular file"):
        _read_strict_secret_file(str(fifo_path))


def test_category2_load_ctl_keyring_never_uses_etc_kanban_keys_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """load_ctl_keyring defaults to STOR-06 resolve_keyring_path() not /etc/kanban/keys.json."""
    for env_var in ("KANBAN_KEYRING_FILE", "KB_KEYRING_PATH", "KB_DATA_DIR", "KANBAN_DATA_DIR"):
        monkeypatch.delenv(env_var, raising=False)

    captured: list[Path] = []

    def _fake_load(target: str | Path | None = None) -> MagicMock:
        assert target is not None
        captured.append(Path(target))
        msg = "missing"
        raise KeyMaterialError(msg)

    with (
        patch("kanban.cli.ctl.load_key_material", side_effect=_fake_load),
        pytest.raises(KeyMaterialError),
    ):
        load_ctl_keyring()

    assert captured == [CANONICAL_KEYRING_PATH]
    assert str(captured[0]) != "/etc/kanban/keys.json"


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_category3_env_and_mode_compatibility_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify STOR-06 keyring alias parity and standalone/production status parity."""
    kr_a = _write_keyring_json(tmp_path / "a" / "keyring.json", mode=0o600)
    kr_b = _write_keyring_json(tmp_path / "b" / "keyring.json", mode=0o600)

    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KB_KEYRING_PATH", str(kr_a))
    assert load_ctl_keyring().master_kek == b"m" * 32

    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(kr_b))
    assert load_ctl_keyring().master_kek == b"m" * 32

    # Standalone status modes
    status_file = tmp_path / "status.json"
    status_file.write_text(
        json.dumps(
            {
                "mode": "standalone_embedded_pg",
                "persistent_volume": True,
                "data_mount_point": "/var/lib/kanban/data",
                "data_mount_fstype": "ext4",
                "tier_b_sandbox_available": True,
            }
        ),
        encoding="utf-8",
    )
    st = get_standalone_status(status_path=status_file)
    assert st["deployment_mode"] == "standalone_embedded_pg"
    assert st["persistent_volume"] is True

    # Corrupt status file falls back gracefully
    status_file.write_text("{corrupt", encoding="utf-8")
    st_prod = get_standalone_status(status_path=status_file)
    assert st_prod["deployment_mode"] == "production_multi_container"

    # Empty status file falls through to settings_mode probe success
    status_file.write_text("   \n", encoding="utf-8")
    monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(status_file))
    fake_settings = SimpleNamespace(deployment_mode="standalone_embedded_pg", air_gap_mode=False)
    fake_probe = SimpleNamespace(
        persistent_volume=True,
        data_mount_point="/var/lib/kanban/data",
        data_mount_fstype="ext4",
        tier_b_sandbox_available=True,
    )
    with patch("kanban.standalone.export_service.probe", return_value=fake_probe):
        st_probe_ok = get_standalone_status(status_path=status_file, settings=fake_settings)  # type: ignore[arg-type]
    assert st_probe_ok["persistent_volume"] is True
    assert st_probe_ok["tier_b_sandbox_available"] is True

    # Standalone fallback when status missing and probe fails
    monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(tmp_path / "missing_status.json"))
    with patch("kanban.standalone.export_service.probe", side_effect=OSError("no mount")):
        st_sa = get_standalone_status(settings=fake_settings)  # type: ignore[arg-type]
    assert st_sa["deployment_mode"] == "standalone_embedded_pg"

    # Non-DB subcommands, passwordless URLs, flag-after---db-url, and `--` stop-options marker
    assert not check_forbidden_secret_args(["promote", "export-compose", "--domain", "x.local"])
    assert not check_forbidden_secret_args(
        ["restore", "--target-db-url", "postgresql://localhost/d"]
    )
    assert not check_forbidden_secret_args(["backup", "create", "--db-url", "--out", "a.kbbak"])
    assert not check_forbidden_secret_args(["--", "--db-url", "postgresql://u:p@h/d"])


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_category4_secret_file_bounds_and_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify size bounds, UTF-8 checks, redaction edge cases, and concurrent secret reads."""
    oversized = _write_secret_file(
        tmp_path / "huge.txt",
        "A" * (MAX_SECRET_FILE_BYTES + 1),
        0o600,
    )
    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        _read_strict_secret_file(str(oversized))

    bad_utf8 = tmp_path / "bad_utf8.txt"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    bad_utf8.chmod(0o600)
    with pytest.raises(ValueError, match="not valid UTF-8"):
        _read_strict_secret_file(str(bad_utf8))

    empty_f = _write_secret_file(tmp_path / "empty.txt", "  \n\t", 0o600)
    with pytest.raises(ValueError, match="is empty"):
        _read_strict_secret_file(str(empty_f))

    with (
        patch.object(Path, "is_symlink", side_effect=OSError("stat boom")),
        pytest.raises(ValueError, match="Failed to inspect"),
    ):
        _read_strict_secret_file(str(empty_f))

    with (
        patch.object(Path, "is_symlink", return_value=False),
        patch("os.open", side_effect=PermissionError("eacces")),
        pytest.raises(ValueError, match="Failed to open"),
    ):
        _read_strict_secret_file(str(empty_f))

    valid_f = _write_secret_file(tmp_path / "stream_cap.txt", "ok-secret", 0o600)
    fake_stat = SimpleNamespace(st_mode=0o100600, st_size=10)
    with (
        patch("os.fstat", return_value=fake_stat),
        patch("os.read", side_effect=[b"x" * 32769, b"y" * 32769]),
        pytest.raises(ValueError, match="exceeds maximum allowed size"),
    ):
        _read_strict_secret_file(str(valid_f))

    for special_mode in (0o104600, 0o100000):
        with (
            patch("os.fstat", return_value=SimpleNamespace(st_mode=special_mode, st_size=9)),
            pytest.raises(ValueError, match="invalid"),
        ):
            _read_strict_secret_file(str(valid_f))

    conc_file = _write_secret_file(tmp_path / "conc.txt", "concurrent-pass\n", 0o600)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: _read_strict_secret_file(str(conc_file)), range(24)))
    assert all(r == "concurrent-pass" for r in results)

    # URL redaction and password detection boundaries
    assert redact_database_url("postgresql://u:p%40ss@host/db") == "postgresql://u:***@host/db"
    assert (
        redact_database_url("postgresql://u:p@ss@host:bad/db") == "postgresql://u:***@host:bad/db"
    )
    assert redact_database_url("postgresql://user@host:bad/db") == "postgresql://user@host:bad/db"
    assert redact_database_url("postgresql://host:bad/db") == "postgresql://host:bad/db"
    assert (
        redact_database_url("postgresql://u@host/db?password=sec&ssl=1")
        == "postgresql://u@host/db?password=***&ssl=1"
    )
    assert redact_database_url("dbname=kanban password=sec") == "dbname=kanban password=***"
    assert not has_database_url_password("")
    assert not has_database_url_password("postgresql://user@localhost:5432/kanban")
    assert not has_database_url_password("postgresql://user@badhost:badport/db")
    assert not has_database_url_password("postgresql://badhost:badport/db")
    assert has_database_url_password("postgresql://u:p@badhost:badport/db")
    assert has_database_url_password("dbname=kanban password=sec")
    assert "***" in _sanitize_error_text(
        "err postgresql+asyncpg://u:pw@h/d",
        "postgresql://u:pw@h/d",
    )
    monkeypatch.delenv("KB_BACKUP_KEY", raising=False)


def test_category4_cli_error_and_fallback_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise remaining cli/ops and cli/ctl error and fallback branches."""
    d_fb = tmp_path / "fb_dir"
    d_fb.mkdir()
    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(d_fb))
    with patch("sys.stdin.isatty", return_value=False):
        assert _resolve_fallback_key_source() is None
    empty_fb = _write_secret_file(tmp_path / "fb_empty.txt", "  \n", 0o600)
    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(empty_fb))
    with patch("sys.stdin.isatty", return_value=False):
        assert _resolve_fallback_key_source() is None
    valid_fb = _write_secret_file(tmp_path / "fb_valid.txt", "fb-pass\n", 0o600)
    monkeypatch.setenv("KB_BACKUP_PASSPHRASE_FILE", str(valid_fb))
    assert isinstance(_resolve_fallback_key_source(), PassphraseKeySource)
    monkeypatch.delenv("KB_BACKUP_PASSPHRASE_FILE", raising=False)

    with patch("argparse.ArgumentParser.parse_args", return_value=argparse.Namespace()):
        assert ops_main(["backup", "create"]) == 2
        assert ctl_main(["backup", "create"]) == 2

    monkeypatch.delenv("KB_BACKUP_KEY", raising=False)
    with (
        patch("sys.stdin.isatty", return_value=True),
        patch("getpass.getpass", return_value="tty_secret"),
    ):
        assert isinstance(_resolve_fallback_key_source(), PassphraseKeySource)

    monkeypatch.setenv("KB_BACKUP_KEY", _b64url(b"z" * 32))
    assert isinstance(_resolve_fallback_key_source(), RawKeySource)
    monkeypatch.delenv("KB_BACKUP_KEY", raising=False)

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KB_DB_URL", raising=False)
    assert ops_main(["backup", "create", "--out", str(tmp_path / "x.kbbak")]) == 2
    assert ops_main(["backup", "verify", "--in", str(tmp_path / "missing.kbbak")]) == 2
    assert ops_main(["restore", "--in", str(tmp_path / "missing.kbbak")]) == 2
    assert ops_main(["--help"]) == 0
    assert ops_main([]) == 2
    assert ctl_main(["--help"]) == 0
    assert ctl_main([]) == 2

    archive = tmp_path / "exist.kbbak"
    archive.write_bytes(b"x")
    monkeypatch.setenv("KB_BACKUP_KEY", _b64url(b"a" * 32))
    _assert_cli_subcommand_error_codes(tmp_path, archive, monkeypatch)


def _assert_cli_subcommand_error_codes(
    tmp_path: Path,
    archive: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify backup, verify, restore, and promote error exit codes."""
    with patch("kanban.cli.ops.create_backup", side_effect=BackupError("b_err")):
        assert (
            ops_main(
                [
                    "backup",
                    "create",
                    "--out",
                    str(archive),
                    "--db-url",
                    "postgresql://localhost/db",
                ]
            )
            == 2
        )
    with patch("kanban.cli.ops.create_backup", side_effect=RuntimeError("r_err")):
        assert (
            ops_main(
                [
                    "backup",
                    "create",
                    "--out",
                    str(archive),
                    "--db-url",
                    "postgresql://localhost/db",
                ]
            )
            == 1
        )
    with patch("kanban.cli.ops.verify_backup", side_effect=BackupIntegrityError("bad")):
        assert ops_main(["backup", "verify", "--in", str(archive)]) == 2
    with patch("kanban.cli.ops.restore_backup", side_effect=TargetDatabaseNotEmptyError("full")):
        assert (
            ops_main(
                [
                    "restore",
                    "--in",
                    str(archive),
                    "--target-db-url",
                    "postgresql://localhost/db",
                ]
            )
            == 2
        )
    with patch("kanban.cli.ops.restore_backup", side_effect=RuntimeError("boom")):
        assert (
            ops_main(
                [
                    "restore",
                    "--in",
                    str(archive),
                    "--target-db-url",
                    "postgresql://localhost/db",
                ]
            )
            == 1
        )
    with patch("kanban.cli.ops.export_production_bundle", side_effect=OSError("disk")):
        assert (
            ops_main(
                [
                    "promote",
                    "export-compose",
                    "--out-dir",
                    str(tmp_path / "comp"),
                    "--domain",
                    "example.com",
                ]
            )
            == 1
        )
    assert (
        _handle_promote_compose(
            argparse.Namespace(
                out_dir=str(tmp_path / "comp_ok"),
                domain="example.com",
                carry_over_keyring=None,
            )
        )
        == 0
    )
    assert (
        _handle_backup_verify(
            argparse.Namespace(
                in_file=str(tmp_path / "no_such.kbbak"),
                key_env=None,
                passphrase_file=None,
            )
        )
        == 2
    )

    with pytest.raises(ValueError, match="is not set or empty"):
        _resolve_key_source("MISSING_VAR_XYZ", None)
    monkeypatch.setenv("VALID_RAW_VAR", _b64url(b"r" * 32))
    assert isinstance(_resolve_key_source("VALID_RAW_VAR", None), RawKeySource)
    monkeypatch.delenv("KB_BACKUP_KEY", raising=False)
    with pytest.raises(ValueError, match="Key source required"):
        _resolve_key_source(None, None)

    monkeypatch.delenv("TARGET_DATABASE_URL", raising=False)
    assert ops_main(["restore", "--in", str(archive)]) == 2
    assert (
        ops_main(
            [
                "backup",
                "create",
                "--out",
                str(archive),
                "--db-url",
                "postgresql://localhost/db",
            ]
        )
        == 2
    )
    assert (
        ops_main(
            [
                "restore",
                "--in",
                str(archive),
                "--target-db-url",
                "postgresql://localhost/db",
            ]
        )
        == 2
    )


@pytest.mark.asyncio
async def test_category4_export_service_crypto_boundaries() -> None:
    """Exercise export_service.py crypto error branches."""
    with pytest.raises(ExportBackupError, match="Either passphrase or master_kek"):
        encrypt_backup(b"data")
    with pytest.raises(ExportRestoreError, match="Payload too short"):
        decrypt_backup(b"short")
    with pytest.raises(ExportRestoreError, match="Invalid magic header"):
        decrypt_backup(b"NOPE" + b"\x00" * 50)
    with pytest.raises(ExportRestoreError, match="Unsupported backup version"):
        decrypt_backup(b"KBKP\x99" + b"\x00" * 50)
    with pytest.raises(ExportRestoreError, match="Unknown KDF mode"):
        decrypt_backup(b"KBKP\x01\x99" + b"\x00" * 50)

    pw_val = "pw"
    wrong_pw = "wrong"
    enc_p = encrypt_backup(b"hello", passphrase=pw_val)
    with pytest.raises(ExportRestoreError, match="Passphrase required"):
        decrypt_backup(enc_p)
    with pytest.raises(ExportRestoreError, match="Decryption failed"):
        decrypt_backup(enc_p, passphrase=wrong_pw)

    enc_k = encrypt_backup(b"hello", master_kek=b"k" * 32)
    with pytest.raises(ExportRestoreError, match="MASTER_KEK required"):
        decrypt_backup(enc_k)


@pytest.mark.asyncio
async def test_category4_export_service_pg_dump_boundaries(tmp_path: Path) -> None:
    """Exercise run_pg_dump subprocess and ops socket branches."""
    with pytest.raises(ExportBackupError, match="pg_dump binary not found"):
        await run_pg_dump(pg_dump_bin="/nonexistent/pg_dump_missing")

    with (
        patch("asyncio.create_subprocess_exec", side_effect=RuntimeError("exec err")),
        pytest.raises(ExportBackupError, match="Subprocess execution error"),
    ):
        await run_pg_dump(pg_dump_bin="pg_dump")

    with patch("asyncio.create_subprocess_exec") as mock_exec:
        proc_ok = AsyncMock()
        proc_ok.communicate = AsyncMock(return_value=(b"EMPTY_URL_DUMP", b""))
        proc_ok.returncode = 0
        mock_exec.return_value = proc_ok
        out_empty = await run_pg_dump(pg_dump_bin="pg_dump", database_url="postgresql://")
        assert out_empty == b"EMPTY_URL_DUMP"

    with patch("asyncio.create_subprocess_exec") as mock_exec:
        proc_fail = AsyncMock()
        proc_fail.communicate = AsyncMock(return_value=(b"", b"fatal: auth failed"))
        proc_fail.returncode = 1
        mock_exec.return_value = proc_fail
        with pytest.raises(ExportBackupError, match="pg_dump exited with code 1"):
            await run_pg_dump(
                pg_dump_bin="pg_dump",
                database_url="postgresql://u:pw@db.host:5432/kanban",
                extra_env={"PGSSLMODE": "require"},
            )

    sock_path = tmp_path / ".kb_ops.sock"
    sock_path.write_text("", encoding="utf-8")

    fake_sock_ok = MagicMock()
    fake_sock_ok.__enter__ = MagicMock(return_value=fake_sock_ok)
    fake_sock_ok.__exit__ = MagicMock(return_value=False)
    fake_sock_ok.recv = MagicMock(
        side_effect=[
            json.dumps(
                {"status": "ok", "data_b64": base64.b64encode(b"SOCK_DUMP").decode()}
            ).encode("utf-8")
            + b"\n"
        ]
    )
    with (
        patch.object(Path, "is_socket", return_value=True),
        patch("socket.socket", return_value=fake_sock_ok),
    ):
        assert await run_pg_dump(socket_dir=str(tmp_path)) == b"SOCK_DUMP"

    fake_sock_eof = MagicMock()
    fake_sock_eof.__enter__ = MagicMock(return_value=fake_sock_eof)
    fake_sock_eof.__exit__ = MagicMock(return_value=False)
    fake_sock_eof.recv = MagicMock(side_effect=[b""])
    with (
        patch.object(Path, "is_socket", return_value=True),
        patch("socket.socket", return_value=fake_sock_eof),
        patch("asyncio.create_subprocess_exec") as mock_exec,
    ):
        proc_fb = AsyncMock()
        proc_fb.communicate = AsyncMock(return_value=(b"FALLBACK_DUMP", b""))
        proc_fb.returncode = 0
        mock_exec.return_value = proc_fb
        fb_out = await run_pg_dump(pg_dump_bin="pg_dump", socket_dir=str(tmp_path))
        assert fb_out == b"FALLBACK_DUMP"

    fake_sock_err = MagicMock()
    fake_sock_err.__enter__ = MagicMock(return_value=fake_sock_err)
    fake_sock_err.__exit__ = MagicMock(return_value=False)
    fake_sock_err.recv = MagicMock(
        side_effect=[json.dumps({"status": "error", "message": "denied"}).encode() + b"\n"]
    )
    with (
        patch.object(Path, "is_socket", return_value=True),
        patch("socket.socket", return_value=fake_sock_err),
        pytest.raises(ExportBackupError, match="Privileged pg_dump failed"),
    ):
        await run_pg_dump(socket_dir=str(tmp_path))

    await asyncio.sleep(0)
