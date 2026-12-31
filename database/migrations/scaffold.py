# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Database migration scaffolding generator.

Deterministic CLI generator for forward Alembic migrations conforming to:
- sqlfile.NAME_PATTERN (^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+$)
- Linear single-head Alembic chain enforcement
- Pre-populated .up.sql, .down.sql, version python file, and migration unit test
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from alembic.config import Config
from alembic.script import ScriptDirectory

MIGRATION_REVISION_PATTERN = re.compile(r"^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+$")
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,45}$")
TemplateKind = Literal["tenant", "isolated", "func"]

# Template 1: Tenant-Scoped Table
TENANT_UP_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE TABLE IF NOT EXISTS {table} (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS idx_{table}_workspace_id ON {table} (workspace_id);

ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;

CREATE POLICY {table}_select_rls ON {table}
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

CREATE POLICY {table}_insert_rls ON {table}
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

CREATE POLICY {table}_update_rls ON {table}
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

CREATE POLICY {table}_delete_rls ON {table}
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

REVOKE ALL ON TABLE {table} FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO kanban_app;
GRANT SELECT ON TABLE {table} TO app_rls_reader;
"""

TENANT_DOWN_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

DROP TABLE IF EXISTS {table} CASCADE;
"""

# Template 2: Isolated Table (kb_auth_owner / kb_infra_owner)
ISOLATED_UP_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE TABLE IF NOT EXISTS {table} (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    secret_payload TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE {table} OWNER TO kb_auth_owner;
REVOKE ALL ON {table} FROM PUBLIC, kanban_app, app_rls_reader;

ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;

CREATE POLICY {table}_owner_all ON {table}
    FOR ALL TO kb_auth_owner USING (true) WITH CHECK (true);
"""

ISOLATED_DOWN_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

DROP TABLE IF EXISTS {table} CASCADE;
"""

# Template 3: SECURITY DEFINER Function
FUNC_UP_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE OR REPLACE FUNCTION kb_auth.{func_name}(
    p_workspace_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION kb_auth.{func_name}(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.{func_name}(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.{func_name}(UUID) TO kanban_app;
"""

FUNC_DOWN_TEMPLATE = """-- Copyright {year} Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

DROP FUNCTION IF EXISTS kb_auth.{func_name}(UUID);
"""

VERSION_PY_TEMPLATE = '''# Copyright {year} Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""{escaped_message}

Revision ID: {rev_id}
Revises: {down_revision}
Create Date: {create_date}
"""

from collections.abc import Sequence

from database.migrations.sqlfile import execute_sql_file

# revision identifiers, used by Alembic.
revision: str = {rev_id_lit}
down_revision: str | None = {down_revision_lit}
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply {rev_id} migration."""
    execute_sql_file({up_sql_lit})


def downgrade() -> None:
    """Revert {rev_id} migration."""
    execute_sql_file({down_sql_lit})
'''

TEST_MIGRATION_TEMPLATE = '''# Copyright {year} Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for {rev_id}."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_{rev_id}_migration_lifecycle() -> None:
    """Verify {rev_id} upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of({rev_id_lit})
        assert prev_rev == {down_revision_lit}

        # 1. Upgrade to {rev_id}
        await harness.upgrade({rev_id_lit})

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        # 3. Upgrade back to head
        await harness.upgrade({rev_id_lit})
'''


def _escape_docstring_text(value: str) -> str:
    """Escape arbitrary text via repr() so it cannot break out of a Python triple-quoted string."""
    return repr(value)[1:-1].replace('"', '\\"')


def _double_quoted_repr(value: str) -> str:
    """Render a Python double-quoted string literal escaped safely via repr()."""
    return f'"{_escape_docstring_text(value)}"'


def _validate_identifier(name: str, *, kind: str) -> str:
    """Validate SQL identifier (<= 46 chars so idx_<table>_workspace_id <= 63)."""
    cleaned = name.strip()
    if not IDENTIFIER_PATTERN.match(cleaned):
        msg = (
            f"Invalid {kind} name '{cleaned}'. Must match pattern "
            f"'{IDENTIFIER_PATTERN.pattern}' (keeps idx_<table>_workspace_id <= 63 chars)."
        )
        raise ValueError(msg)
    return cleaned


def _render_sql_templates(
    *,
    template: TemplateKind,
    year: int,
    identifier: str,
) -> tuple[str, str]:
    """Render paired (up_sql, down_sql) templates for the selected migration kind."""
    if template == "isolated":
        return (
            ISOLATED_UP_TEMPLATE.format(year=year, table=identifier),
            ISOLATED_DOWN_TEMPLATE.format(year=year, table=identifier),
        )
    if template == "func":
        return (
            FUNC_UP_TEMPLATE.format(year=year, func_name=identifier),
            FUNC_DOWN_TEMPLATE.format(year=year, func_name=identifier),
        )
    return (
        TENANT_UP_TEMPLATE.format(year=year, table=identifier),
        TENANT_DOWN_TEMPLATE.format(year=year, table=identifier),
    )


def _reject_symlink(path: Path, *, label: str) -> None:
    """Reject symlink paths to prevent arbitrary file overwrite outside the migration tree."""
    if path.is_symlink():
        msg = f"Refusing to write through symlink {label}: {path}"
        raise ValueError(msg)


@dataclass(frozen=True)
class ScaffoldResult:
    """Result of scaffolding a migration."""

    rev_id: str
    down_revision: str
    version_file: Path
    up_sql_file: Path
    down_sql_file: Path
    test_file: Path


def scaffold_migration(  # noqa: PLR0913
    rev_id: str,
    message: str,
    *,
    table: str | None = None,
    template: TemplateKind = "tenant",
    alembic_ini_path: Path | str = "database/alembic.ini",
    base_dir: Path | str = "database",
) -> ScaffoldResult:
    """Generate migration files for a new forward revision."""
    rev_id = rev_id.strip()
    if not MIGRATION_REVISION_PATTERN.match(rev_id):
        msg = (
            f"Invalid revision ID '{rev_id}'. Must match pattern "
            f"'{MIGRATION_REVISION_PATTERN.pattern}' (e.g. 'p4_19_my_feature')."
        )
        raise ValueError(msg)

    cfg = Config(str(alembic_ini_path))
    sd = ScriptDirectory.from_config(cfg)
    heads = sd.get_heads()

    if len(heads) != 1:
        msg = (
            f"Alembic chain has {len(heads)} heads: {heads}. "
            f"Expected exactly 1 single head. Refusing to scaffold."
        )
        raise RuntimeError(msg)

    down_revision = heads[0].strip()
    if not MIGRATION_REVISION_PATTERN.match(down_revision):
        msg = (
            f"Current Alembic head '{down_revision}' does not match pattern "
            f"'{MIGRATION_REVISION_PATTERN.pattern}'. Refusing to scaffold."
        )
        raise RuntimeError(msg)

    base_path = Path(base_dir).resolve()
    versions_dir = base_path / "migrations" / "versions"
    sql_dir = base_path / "migrations" / "sql"
    tests_dir = base_path / "tests" / "migrations"

    for dir_path in (
        base_path / "migrations",
        versions_dir,
        sql_dir,
        base_path / "tests",
        tests_dir,
    ):
        _reject_symlink(dir_path, label="directory")

    version_file = versions_dir / f"{rev_id}.py"
    up_sql_file = sql_dir / f"{rev_id}.up.sql"
    down_sql_file = sql_dir / f"{rev_id}.down.sql"
    test_file = tests_dir / f"test_{rev_id}_migration.py"

    for target in (version_file, up_sql_file, down_sql_file, test_file):
        _reject_symlink(target, label="output path")
        if target.exists():
            msg = f"Target file already exists: {target}"
            raise FileExistsError(msg)

    # Prepare SQL contents
    current_year = datetime.now(UTC).year
    create_date = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.000000")
    raw_identifier = table if table is not None else rev_id.split("_", 2)[-1]
    identifier_kind = "function" if template == "func" else "table"
    validated_identifier = _validate_identifier(raw_identifier, kind=identifier_kind)

    up_sql, down_sql = _render_sql_templates(
        template=template,
        year=current_year,
        identifier=validated_identifier,
    )

    rev_id_lit = _double_quoted_repr(rev_id)
    down_revision_lit = _double_quoted_repr(down_revision)
    version_py = VERSION_PY_TEMPLATE.format(
        year=current_year,
        escaped_message=_escape_docstring_text(message.strip()),
        rev_id=rev_id,
        down_revision=down_revision,
        rev_id_lit=rev_id_lit,
        down_revision_lit=down_revision_lit,
        up_sql_lit=_double_quoted_repr(f"{rev_id}.up.sql"),
        down_sql_lit=_double_quoted_repr(f"{rev_id}.down.sql"),
        create_date=create_date,
    )

    test_py = TEST_MIGRATION_TEMPLATE.format(
        year=current_year,
        rev_id=rev_id,
        rev_id_lit=rev_id_lit,
        down_revision_lit=down_revision_lit,
    )

    # Ensure directories exist
    versions_dir.mkdir(parents=True, exist_ok=True)
    sql_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    # Write files
    version_file.write_text(version_py, encoding="utf-8")
    up_sql_file.write_text(up_sql, encoding="utf-8")
    down_sql_file.write_text(down_sql, encoding="utf-8")
    test_file.write_text(test_py, encoding="utf-8")

    return ScaffoldResult(
        rev_id=rev_id,
        down_revision=down_revision,
        version_file=version_file,
        up_sql_file=up_sql_file,
        down_sql_file=down_sql_file,
        test_file=test_file,
    )
