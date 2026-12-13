"""Root dispatcher for kanban-ctl operator command-line interface.

Exposes operations (backup, restore, promote) and future administrative commands
with centralized argument validation and strict secret hygiene.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from kanban.cli.auth import register_auth_subparsers
from kanban.cli.db import register_db_subparsers
from kanban.cli.export import register_export_subparsers
from kanban.cli.import_plane import register_import_subparsers
from kanban.cli.jobs import register_jobs_subparsers
from kanban.cli.ops import (
    FORBIDDEN_ARGV_MSG,
    check_forbidden_secret_args,
    register_ops_subparsers,
)
from kanban.cli.verify_cutover import register_cutover_subparsers
from kanban.logging import configure_logging
from kanban.security.keys import load_key_material
from kanban.storage_contracts import resolve_keyring_path

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from kanban.security.keys import KeyMaterial


def load_ctl_keyring(keyring_path: str | Path | None = None) -> KeyMaterial:
    """Load platform cryptographic keyring for kanban-ctl with 0600 permissions."""
    # CASCADING CONTRACT [STOR-06]: Resolve keyring path via resolve_keyring_path().
    target = resolve_keyring_path(override=keyring_path)
    return load_key_material(target)


def main(argv: Sequence[str] | None = None) -> int:
    """Execute kanban-ctl root CLI."""
    configure_logging()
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
    register_jobs_subparsers(subparsers)
    register_auth_subparsers(subparsers)
    register_export_subparsers(subparsers)
    register_import_subparsers(subparsers)
    register_cutover_subparsers(subparsers)
    register_db_subparsers(subparsers)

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
