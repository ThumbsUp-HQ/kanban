# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Database migration and RLS audit CLI subcommands for kanban-ctl.

Thin wrapper delegating to database.migrations.cli and kanban.security.lemmas.rls_prover
to preserve unidirectional module layering.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from database.migrations.cli import _cmd_check_migrations, _cmd_new_migration
from database.seeds.achievement_catalog import seed_achievement_definitions_from_url
from database.session import create_rls_engine
from kanban.cli.ops import (
    FORBIDDEN_ARGV_MSG,
    _sanitize_error_text,
    has_database_url_password,
)
from kanban.security.lemmas.rls_prover import (
    RlsEquivalenceReport,
    verify_rls_catalog_equivalence,
)


def _normalize_async_db_url(raw_url: str) -> str:
    """Ensure SQLAlchemy PostgreSQL URL targets the asyncpg driver."""
    stripped = raw_url.strip()
    if stripped.startswith("postgres://"):
        return "postgresql+asyncpg://" + stripped.removeprefix("postgres://")
    if stripped.startswith("postgresql://"):
        return "postgresql+asyncpg://" + stripped.removeprefix("postgresql://")
    return stripped


def _resolve_cli_db_url(args: argparse.Namespace) -> tuple[str | None, int]:
    """Resolve database URL from `--db-url` or environment with secret-argv hygiene.

    Returns `(resolved_url_or_none, error_exit_code)`.
    """
    arg_url = getattr(args, "db_url", None)
    if isinstance(arg_url, str) and arg_url.strip():
        if has_database_url_password(arg_url):
            sys.stderr.write(FORBIDDEN_ARGV_MSG + "\n")
            return None, 2
        return arg_url.strip(), 0

    env_url = (
        os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or os.environ.get("KB_DATABASE_URL")
    )
    if not env_url or not env_url.strip():
        sys.stderr.write(
            "Missing --db-url, KANBAN_MIGRATOR_DATABASE_URL, DATABASE_URL, or KB_DATABASE_URL\n"
        )
        return None, 1
    return env_url.strip(), 0


async def _execute_rls_audit(
    db_url: str,
    *,
    run_equivalence_probes: bool,
) -> RlsEquivalenceReport:
    """Connect to PostgreSQL and execute `verify_rls_catalog_equivalence`."""
    engine = create_rls_engine(_normalize_async_db_url(db_url), pool_size=1, max_overflow=0)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return await verify_rls_catalog_equivalence(
                session,
                run_equivalence_probes=run_equivalence_probes,
            )
    finally:
        await engine.dispose()


def _cmd_audit_rls(args: argparse.Namespace) -> int:
    """Execute 4-verdict PostgreSQL RLS catalog and capability equivalence audit."""
    db_url, err_code = _resolve_cli_db_url(args)
    if db_url is None:
        return err_code

    run_eq = bool(getattr(args, "equivalence", True))
    try:
        report = asyncio.run(_execute_rls_audit(db_url, run_equivalence_probes=run_eq))
    except Exception as exc:  # noqa: BLE001
        safe_msg = _sanitize_error_text(str(exc), secret_url=db_url)
        sys.stderr.write(f"❌ Failed to execute RLS catalog audit: {safe_msg}\n")
        return 1

    json_out = getattr(args, "json_out", None)
    if json_out == "-":
        sys.stdout.write(report.to_json() + "\n")
    elif isinstance(json_out, str) and json_out.strip():
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report.to_json() + "\n", encoding="utf-8")
        sys.stdout.write(report.format_lines())
        sys.stdout.write(f"Wrote pgrls audit report JSON to {out_path}\n")
    else:
        sys.stdout.write(report.format_lines())

    return report.exit_code


def _cmd_seed_achievements(args: argparse.Namespace) -> int:
    """Idempotently seed all 76 Meatloaf achievement definitions."""
    db_url, err_code = _resolve_cli_db_url(args)
    if db_url is None:
        return err_code
    seeded = asyncio.run(seed_achievement_definitions_from_url(str(db_url)))
    if getattr(args, "json_out", False):
        sys.stdout.write(json.dumps({"seeded": seeded}) + "\n")
    else:
        sys.stdout.write(f"Seeded {seeded} Meatloaf achievement definitions.\n")
    return 0


def register_db_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register 'db' subcommand group on kanban-ctl."""
    db_parser = subparsers.add_parser(
        "db",
        help="Database migration and schema governance commands",
    )
    db_subs = db_parser.add_subparsers(dest="db_action", required=True)

    # kanban-ctl db new-migration
    new_p = db_subs.add_parser(
        "new-migration",
        help="Generate a new linear Alembic migration with SQL and test templates",
    )
    new_p.add_argument(
        "rev_id",
        help="Revision ID (e.g. p4_19_my_feature, must match ^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+$)",
    )
    new_p.add_argument(
        "--message",
        "-m",
        required=True,
        help="Human-readable summary of the migration",
    )
    new_p.add_argument(
        "--table",
        "-t",
        default=None,
        help="Target table or function name (defaults to slug from rev_id)",
    )
    new_p.add_argument(
        "--template",
        choices=["tenant", "isolated", "func"],
        default="tenant",
        help="SQL template kind: tenant (default), isolated, or func",
    )
    new_p.add_argument(
        "--alembic-ini",
        default="database/alembic.ini",
        help="Path to alembic.ini (default: database/alembic.ini)",
    )
    new_p.add_argument(
        "--base-dir",
        default="database",
        help="Path to database root directory (default: database)",
    )
    new_p.add_argument(
        "--json-out",
        action="store_true",
        help="Output result as JSON",
    )
    new_p.set_defaults(func=_cmd_new_migration)

    # kanban-ctl db check-migrations
    check_p = db_subs.add_parser(
        "check-migrations",
        help="Validate migration consistency, naming, and linear chain",
    )
    check_p.add_argument(
        "--static-only",
        action="store_true",
        default=False,
        help="Run fast offline static checks without connecting to PostgreSQL",
    )
    check_p.add_argument(
        "--db-url",
        default=None,
        help="PostgreSQL connection URL for full catalog validation",
    )
    check_p.add_argument(
        "--alembic-ini",
        default="database/alembic.ini",
        help="Path to alembic.ini (default: database/alembic.ini)",
    )
    check_p.add_argument(
        "--base-dir",
        default="database",
        help="Path to database root directory (default: database)",
    )
    check_p.add_argument(
        "--json-out",
        action="store_true",
        help="Output validation report as JSON",
    )
    check_p.set_defaults(func=_cmd_check_migrations)

    # kanban-ctl db seed-achievements
    seed_p = db_subs.add_parser(
        "seed-achievements",
        help="Idempotently seed the 76 Meatloaf achievement definitions",
    )
    seed_p.add_argument(
        "--db-url",
        default=None,
        help="PostgreSQL connection URL (defaults to KANBAN_MIGRATOR_DATABASE_URL / DATABASE_URL)",
    )
    seed_p.add_argument(
        "--json-out",
        action="store_true",
        help="Output JSON summary",
    )
    seed_p.set_defaults(func=_cmd_seed_achievements)

    # kanban-ctl db audit-rls
    audit_p = db_subs.add_parser(
        "audit-rls",
        help="Run 4-verdict PostgreSQL RLS catalog and SQL-vs-Python capability equivalence audit",
    )
    audit_p.add_argument(
        "--equivalence",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Execute SAVEPOINT-isolated SQL-vs-Python equivalence probes (default: True)",
    )
    audit_p.add_argument(
        "--db-url",
        default=None,
        help="PostgreSQL connection URL without inline password",
    )
    audit_p.add_argument(
        "--json-out",
        default=None,
        help="Write kb-pgrls-audit/v1 JSON report to file path or '-' for stdout",
    )
    audit_p.set_defaults(func=_cmd_audit_rls)
