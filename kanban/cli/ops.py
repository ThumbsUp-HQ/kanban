"""Operational CLI subcommands for backup, restore, and production promotion.

Registers backup, restore, and promote subcommands under kanban-ctl with strict
process-list secret hygiene, fail-closed validation, and structured console reports.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import getpass
import os
import re
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy.engine.url import make_url

from kanban.ops.backup_crypto import (
    BackupCryptoError,
    BackupIntegrityError,
    KeySource,
    PassphraseKeySource,
    RawKeySource,
)
from kanban.ops.backup_service import (
    BackupError,
    RestoreError,
    TargetDatabaseNotEmptyError,
    create_backup,
    restore_backup,
    verify_backup,
)
from kanban.ops.compose_export import export_production_bundle
from kanban.standalone.export_service import redact_database_url

if TYPE_CHECKING:
    from collections.abc import Sequence

FORBIDDEN_ARGV_MSG: Final[str] = (
    "Error: SECRET_IN_ARGV_FORBIDDEN: Passing keys, passphrases, or database passwords as "
    "command-line arguments is strictly forbidden to prevent disclosure in process lists (ps). "
    "Use --key-env, --passphrase-file, or environment variables / mode 0600 credential files."
)
MAX_SECRET_FILE_BYTES: Final[int] = 65536
_DB_QUERY_PW_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[?&\s])password=",
    re.IGNORECASE,
)
_INLINE_URL_PW_RE: Final[re.Pattern[str]] = re.compile(
    r"([a-zA-Z0-9+.-]+://[^/\s:@]*:)[^/\s@]+(@)",
)


def has_database_url_password(raw_url: str) -> bool:
    """Return True if raw_url embeds a database password in userinfo or query parameters."""
    if not raw_url:
        return False
    try:
        parsed = make_url(raw_url)
    except Exception:  # noqa: BLE001
        scheme_sep = raw_url.find("://")
        if scheme_sep != -1:
            rest = raw_url[scheme_sep + 3 :]
            cut = len(rest)
            for delim in ("/", "?", "#"):
                idx = rest.find(delim)
                if idx != -1 and idx < cut:
                    cut = idx
            authority = rest[:cut]
            if "@" in authority:
                userinfo, _ = authority.rsplit("@", 1)
                if ":" in userinfo:
                    return True
        return bool(_DB_QUERY_PW_RE.search(raw_url))

    if parsed.password is not None:
        return True
    if any(k.lower() == "password" for k in parsed.query):
        return True
    return bool(_DB_QUERY_PW_RE.search(raw_url))


def _sanitize_error_text(message: str, secret_url: str | None = None) -> str:
    """Redact any embedded DB credentials before writing errors to stderr."""
    sanitized = message
    if secret_url and secret_url in sanitized:
        sanitized = sanitized.replace(secret_url, redact_database_url(secret_url))
    return _INLINE_URL_PW_RE.sub(r"\1***\2", sanitized)


_FORBIDDEN_SECRET_FLAGS: Final[tuple[str, ...]] = (
    "--key",
    "--passphrase",
    "--password",
    "--temp-password",
    "--token",
    "--setup-token",
    "--secret",
    "--api-key",
)
_FORBIDDEN_SECRET_PREFIXES: Final[tuple[str, ...]] = tuple(
    f"{flag}=" for flag in _FORBIDDEN_SECRET_FLAGS
)


def check_forbidden_secret_args(argv: Sequence[str]) -> bool:
    """Return True if any forbidden secret parameter is found on argv."""
    expect_db_url_value = False
    for arg in argv:
        if expect_db_url_value:
            expect_db_url_value = False
            if not arg.startswith("-"):
                if has_database_url_password(arg):
                    return True
                continue
        if arg == "--":
            break
        if arg in _FORBIDDEN_SECRET_FLAGS or arg.startswith(_FORBIDDEN_SECRET_PREFIXES):
            return True
        if arg in ("--db-url", "--target-db-url"):
            expect_db_url_value = True
            continue
        if arg.startswith(("--db-url=", "--target-db-url=")):
            _, _, val = arg.partition("=")
            if has_database_url_password(val):
                return True
    return False


def _open_secret_file_nofollow(path: Path, file_path: str, label: str) -> int:
    """Open file_path read-only without following symlinks and return file descriptor."""
    try:
        if path.is_symlink():
            msg = f"{label} must not be a symlink: {file_path}"
            raise ValueError(msg)
    except OSError as exc:
        msg = f"Failed to inspect {label.lower()} {file_path}: {exc}"
        raise ValueError(msg) from exc

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        return os.open(str(path), open_flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"{label} must not be a symlink: {file_path}"
            raise ValueError(msg) from exc
        if exc.errno == errno.ENOENT:
            msg = f"{label} does not exist: {file_path}"
            raise ValueError(msg) from exc
        msg = f"Failed to open {label.lower()} {file_path}: {exc}"
        raise ValueError(msg) from exc


def _validate_secret_file_stat(fd: int, file_path: str, label: str) -> None:
    """Verify opened descriptor refers to a regular file with mode 0600 or 0400."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        msg = f"{label} must be a regular file: {file_path}"
        raise ValueError(msg)

    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o111:
        msg = f"{label} must not have execute permissions: mode is {oct(mode)}"
        raise ValueError(msg)
    if mode & 0o077:
        msg = f"{label} permissions {oct(mode)} too permissive; must be mode 0600 or stricter"
        raise ValueError(msg)
    if mode & 0o7000 or mode not in (0o600, 0o400):
        msg = f"{label} permissions {oct(mode)} invalid; must be mode 0600 or 0400"
        raise ValueError(msg)

    if st.st_size > MAX_SECRET_FILE_BYTES:
        msg = (
            f"{label} exceeds maximum allowed size of {MAX_SECRET_FILE_BYTES} "
            f"bytes ({st.st_size} bytes)"
        )
        raise ValueError(msg)


def _read_bounded_fd(fd: int, file_path: str, label: str) -> str:
    """Read bounded UTF-8 text from an already-validated file descriptor."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_SECRET_FILE_BYTES:
            msg = f"{label} exceeds maximum allowed size of {MAX_SECRET_FILE_BYTES} bytes"
            raise ValueError(msg)
        chunks.append(chunk)

    try:
        content = b"".join(chunks).decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        msg = f"{label} is not valid UTF-8: {file_path}"
        raise ValueError(msg) from exc

    if not content:
        msg = f"{label} is empty: {file_path}"
        raise ValueError(msg)
    return content


def _read_strict_secret_file(file_path: str, *, label: str = "Passphrase file") -> str:
    """Open file_path via O_NOFOLLOW, verify regular file + mode 0600/0400 via fstat, and read."""
    fd = _open_secret_file_nofollow(Path(file_path), file_path, label)
    try:
        _validate_secret_file_stat(fd, file_path, label)
        return _read_bounded_fd(fd, file_path, label)
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _resolve_fallback_key_source() -> KeySource | None:
    """Check standard environment variables or interactive tty prompt."""
    env_key = os.environ.get("KB_BACKUP_KEY")
    if env_key:
        return RawKeySource(env_key)

    env_pass_file = os.environ.get("KB_BACKUP_PASSPHRASE_FILE")
    if env_pass_file:
        try:
            content = _read_strict_secret_file(env_pass_file, label="Passphrase file")
        except ValueError as err:
            err_msg = str(err)
            if (
                "must be a regular file" in err_msg
                or "is empty" in err_msg
                or "does not exist" in err_msg
            ):
                pass
            else:
                raise
        else:
            return PassphraseKeySource(content)

    if sys.stdin.isatty():
        prompted = getpass.getpass("Enter backup passphrase: ").strip()
        if prompted:
            return PassphraseKeySource(prompted)

    return None


def _resolve_key_source(
    key_env: str | None,
    passphrase_file: str | None,
) -> KeySource:
    """Resolve KeySource from environment variable or passphrase file."""
    if key_env:
        val = os.environ.get(key_env)
        if not val:
            msg = f"Environment variable {key_env} is not set or empty"
            raise ValueError(msg)
        return RawKeySource(val)

    if passphrase_file:
        content = _read_strict_secret_file(passphrase_file, label="Passphrase file")
        return PassphraseKeySource(content)

    fallback = _resolve_fallback_key_source()
    if fallback is not None:
        return fallback

    msg = (
        "Key source required. Provide --key-env <VAR> or --passphrase-file <PATH> "
        "or set KB_BACKUP_KEY in environment."
    )
    raise ValueError(msg)


def _resolve_db_url_from_sources(
    cli_url: str | None,
    cli_url_file: str | None,
    env_names: tuple[str, ...],
) -> str | None:
    """Resolve database URL from passwordless CLI flag, 0600 file, or env vars."""
    if cli_url:
        if has_database_url_password(cli_url):
            raise ValueError(FORBIDDEN_ARGV_MSG)
        return cli_url
    if cli_url_file:
        return _read_strict_secret_file(cli_url_file, label="Database URL file")
    for env_name in env_names:
        val = os.environ.get(env_name)
        if val:
            return val
    return None


def _handle_backup_create(args: argparse.Namespace) -> int:
    """Handle backup create subcommand."""
    try:
        db_url = _resolve_db_url_from_sources(
            args.db_url,
            getattr(args, "db_url_file", None),
            ("DATABASE_URL", "KB_DB_URL"),
        )
    except ValueError as err:
        sys.stderr.write(f"{err}\n")
        return 2
    if not db_url:
        sys.stderr.write(
            "Error: Database URL is required. Provide --db-url (passwordless), "
            "--db-url-file, or set DATABASE_URL in env.\n"
        )
        return 2

    try:
        key_source = _resolve_key_source(args.key_env, args.passphrase_file)
    except ValueError as err:
        sys.stderr.write(f"Error: {err}\n")
        return 2

    from kanban.storage_contracts import resolve_attachments_dir  # noqa: PLC0415

    out_path = Path(args.out)
    keyring_path = Path(args.keyring) if args.keyring else None
    attachments_dir = (
        Path(args.attachments_dir) if args.attachments_dir else resolve_attachments_dir()
    )

    try:
        summary = create_backup(
            db_url=db_url,
            out_path=out_path,
            key_source=key_source,
            include_secrets=args.include_secrets,
            keyring_path=keyring_path,
            attachments_dir=attachments_dir,
        )
        sys.stdout.write(
            f"Successfully created encrypted backup: {summary.archive_path} "
            f"({summary.size_bytes} bytes, duration {summary.duration_seconds:.2f}s)\n"
            f"Alembic revision: {summary.manifest.alembic_revision}\n"
        )
    except (BackupError, BackupCryptoError, ValueError) as err:
        sys.stderr.write(f"Backup creation failed: {_sanitize_error_text(str(err), db_url)}\n")
        return 2
    except (OSError, RuntimeError) as err:
        sys.stderr.write(f"Unexpected backup error: {_sanitize_error_text(str(err), db_url)}\n")
        return 1

    return 0


def _handle_backup_verify(args: argparse.Namespace) -> int:
    """Handle backup verify subcommand."""
    in_path = Path(args.in_file)
    if not in_path.is_file():
        sys.stderr.write(f"Error: Backup archive not found: {in_path}\n")
        return 2

    try:
        key_source = _resolve_key_source(args.key_env, args.passphrase_file)
        manifest = verify_backup(in_path, key_source)
        keyring_flag = "True" if manifest.includes_keyring_secrets else "False"
        sys.stdout.write(
            f"Archive verification PASSED: {in_path}\n"
            f"Format version: {manifest.format_version}\n"
            f"Created at: {manifest.created_at}\n"
            f"Alembic revision: {manifest.alembic_revision}\n"
            f"Database SHA-256: {manifest.sha256_pgdump}\n"
            f"Includes keyring secrets: {keyring_flag}\n"
        )
    except (BackupIntegrityError, BackupCryptoError, ValueError) as err:
        sys.stderr.write(f"Archive verification FAILED: {err}\n")
        return 2

    return 0


def _validate_restore_args(
    args: argparse.Namespace,
) -> tuple[Path, str, KeySource, Path | None, Path | None] | int:
    """Validate restore arguments and return parsed inputs or error code."""
    in_path = Path(args.in_file)
    if not in_path.is_file():
        sys.stderr.write(f"Error: Backup archive not found: {in_path}\n")
        return 2

    try:
        target_db_url = _resolve_db_url_from_sources(
            args.target_db_url,
            getattr(args, "target_db_url_file", None),
            ("TARGET_DATABASE_URL",),
        )
    except ValueError as err:
        sys.stderr.write(f"{err}\n")
        return 2
    if not target_db_url:
        sys.stderr.write(
            "Error: Target database URL is required via --target-db-url (passwordless), "
            "--target-db-url-file, or TARGET_DATABASE_URL.\n"
        )
        return 2

    try:
        key_source = _resolve_key_source(args.key_env, args.passphrase_file)
    except ValueError as err:
        sys.stderr.write(f"Error: {err}\n")
        return 2

    target_keyring = Path(args.target_keyring) if args.target_keyring else None
    restore_att_dir = Path(args.restore_attachments_dir) if args.restore_attachments_dir else None
    return in_path, target_db_url, key_source, target_keyring, restore_att_dir


def _handle_restore(args: argparse.Namespace) -> int:
    """Handle restore subcommand."""
    res = _validate_restore_args(args)
    if isinstance(res, int):
        return res

    in_path, target_db_url, key_source, target_keyring, restore_att_dir = res

    try:
        report = restore_backup(
            archive_path=in_path,
            target_db_url=target_db_url,
            key_source=key_source,
            confirm_overwrite=args.confirm_overwrite,
            target_keyring_path=target_keyring,
            restore_attachments_dir=restore_att_dir,
        )
        restored_flag = "True" if report.secrets_restored else "False"
        sys.stdout.write(
            f"Restore PASSED into {redact_database_url(target_db_url)}\n"
            f"Workspaces verified: {report.workspaces_verified}\n"
            f"Links audited: {report.links_audited}\n"
            f"Secrets restored: {restored_flag}\n"
            f"Duration: {report.duration_seconds:.2f}s\n"
        )
    except (TargetDatabaseNotEmptyError, RestoreError, BackupIntegrityError) as err:
        sys.stderr.write(
            f"Restore verification failed: {_sanitize_error_text(str(err), target_db_url)}\n"
        )
        return 2
    except (OSError, RuntimeError) as err:
        sys.stderr.write(
            f"Unexpected restore failure: {_sanitize_error_text(str(err), target_db_url)}\n"
        )
        return 1

    return 0


def _handle_promote_compose(args: argparse.Namespace) -> int:
    """Handle promote export-compose subcommand."""
    out_dir = Path(args.out_dir)
    domain = args.domain or "localhost"
    keyring_path = Path(args.carry_over_keyring) if args.carry_over_keyring else None

    try:
        summary = export_production_bundle(
            out_dir=out_dir,
            keyring_path=keyring_path,
            domain=domain,
        )
        carried_over_flag = "True" if summary.carried_over_secrets else "False"
        sys.stdout.write(
            f"Exported production bundle to {summary.out_dir}\n"
            f"Compose file: {summary.compose_path}\n"
            f"Caddyfile: {summary.caddyfile_path}\n"
            f"Environment file: {summary.env_path} (mode 0600)\n"
            f"Carried over keyring secrets: {carried_over_flag}\n"
        )
    except (OSError, RuntimeError, ValueError) as err:
        sys.stderr.write(f"Compose export failed: {err}\n")
        return 1

    return 0


def register_ops_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register backup, restore, and promote command trees under a parent parser."""
    backup_parser = subparsers.add_parser(
        "backup",
        help="Encrypted backup creation and verification commands",
    )
    backup_subs = backup_parser.add_subparsers(dest="backup_subcommand", required=True)

    create_p = backup_subs.add_parser("create", help="Create encrypted backup archive")
    create_p.add_argument("--out", required=True, help="Destination .kbbak archive path")
    create_p.add_argument("--db-url", help="Passwordless database connection URL")
    create_p.add_argument(
        "--db-url-file",
        help="Path to mode 0600 file containing database connection URL",
    )
    create_p.add_argument("--key-env", help="Environment variable containing 256-bit raw key")
    create_p.add_argument("--passphrase-file", help="Path to file containing passphrase")
    create_p.add_argument(
        "--include-secrets",
        action="store_true",
        help="Include MASTER_KEK and KB_AUTH_PEPPER carryover",
    )
    create_p.add_argument("--keyring", help="Path to source standalone keyring.json")
    create_p.add_argument("--attachments-dir", help="Directory of content-addressed attachments")
    create_p.set_defaults(func=_handle_backup_create)

    verify_p = backup_subs.add_parser("verify", help="Verify archive integrity and checksums")
    verify_p.add_argument("--in", dest="in_file", required=True, help="Input .kbbak archive path")
    verify_p.add_argument("--key-env", help="Environment variable containing 256-bit raw key")
    verify_p.add_argument("--passphrase-file", help="Path to file containing passphrase")
    verify_p.set_defaults(func=_handle_backup_verify)

    restore_p = subparsers.add_parser("restore", help="Restore database from encrypted backup")
    restore_p.add_argument("--in", dest="in_file", required=True, help="Input .kbbak archive path")
    restore_p.add_argument(
        "--target-db-url",
        required=False,
        help="Passwordless target PostgreSQL 16 connection URL",
    )
    restore_p.add_argument(
        "--target-db-url-file",
        help="Path to mode 0600 file containing target PostgreSQL 16 connection URL",
    )
    restore_p.add_argument(
        "--confirm-overwrite",
        "--confirm-overwrite-empty-or-drop",
        dest="confirm_overwrite",
        action="store_true",
        help="Allow restoring over a non-empty target database",
    )
    restore_p.add_argument("--key-env", help="Environment variable containing 256-bit raw key")
    restore_p.add_argument("--passphrase-file", help="Path to file containing passphrase")
    restore_p.add_argument("--target-keyring", help="Path to write target keyring.json")
    restore_p.add_argument(
        "--restore-attachments-dir",
        help="Path to restore attachment files",
    )
    restore_p.set_defaults(func=_handle_restore)

    promote_p = subparsers.add_parser("promote", help="Standalone to production promotion helpers")
    promote_subs = promote_p.add_subparsers(dest="promote_subcommand", required=True)

    export_p = promote_subs.add_parser(
        "export-compose",
        help="Export hardened 5-network docker-compose.yml bundle",
    )
    export_p.add_argument(
        "--out-dir",
        required=True,
        help="Destination directory for compose bundle",
    )
    export_p.add_argument("--domain", required=True, help="Domain FQDN for Caddyfile")
    export_p.add_argument(
        "--carry-over-keyring",
        help="Path to standalone keyring.json to carry over MASTER_KEK and pepper",
    )
    export_p.set_defaults(func=_handle_promote_compose)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for standalone ops execution."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if check_forbidden_secret_args(raw_argv):
        sys.stderr.write(FORBIDDEN_ARGV_MSG + "\n")
        return 2

    parser = argparse.ArgumentParser(
        prog="kanban-ctl",
        description="Kanban platform operational management utility",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)
    register_ops_subparsers(subparsers)

    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as err:
        return err.code if isinstance(err.code, int) else 2

    if hasattr(args, "func"):
        return int(args.func(args))

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
