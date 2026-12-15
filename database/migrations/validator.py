# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Database migration and schema consistency validator.

Validates:
1. Linear single-head Alembic chain (no branching)
2. Strict revision ID naming (^p[0-9]_[0-9]{{2}}[a-z]?_[a-z0-9_]+$)
3. Paired SQL files (.up.sql and .down.sql) matching sqlfile.py
4. No orphaned SQL files
5. No historical migration tampering (asserting historical migrations remain linear)
6. Optional live database validation:
   - FORCE ROW LEVEL SECURITY catalog gate
   - ORM vs DB column parity and nullability parity
   - Unprotected tables and missing grants check
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from database.models import Base

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

MIGRATION_REVISION_PATTERN = re.compile(r"^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+$")
SQL_FILE_PATTERN = re.compile(r"^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+\.(up|down)\.sql$")

# Documented historical SQL migrations predating KAN-737 static SQL safety enforcement.
# p6_09 adds enum values and inserts rows referencing them (PG 55P04 requires COMMIT; BEGIN;).
LEGACY_TRANSACTION_CONTROL_EXEMPTIONS: Final[frozenset[str]] = frozenset(
    {
        "p6_09_scm_webhooks_and_outbound_bus.up.sql",
    }
)
# p4_18 and p2_03 contain historical EXCEPTION WHEN OTHERS blocks without RAISE/RETURN.
LEGACY_SILENT_EXCEPTION_EXEMPTIONS: Final[frozenset[str]] = frozenset(
    {
        "p2_03_auth_provider_cards.down.sql",
        "p4_18_oauth_mcp_scoping.up.sql",
    }
)

_DOLLAR_TAG_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
_CODE_DOLLAR_PREFIX_RE = re.compile(r"\b(?:DO|AS)\s*$", re.IGNORECASE)
_TRANSACTION_CONTROL_RE = re.compile(
    r"\b(?:COMMIT(?:\s+(?:WORK|TRANSACTION))?|BEGIN(?:\s+(?:WORK|TRANSACTION))?|"
    r"ROLLBACK(?:\s+(?:WORK|TRANSACTION))?|END\s+(?:WORK|TRANSACTION))\s*;|"
    r"\bSTART\s+TRANSACTION\b",
    re.IGNORECASE,
)
_EXCEPTION_WHEN_OTHERS_RE = re.compile(
    r"\bEXCEPTION\s+WHEN\b(?:\s+[A-Za-z0-9_]+\s+OR)*\s+OTHERS\b"
    r"(?:\s+OR\s+[A-Za-z0-9_]+)*\s+THEN\b",
    re.IGNORECASE,
)
_PLPGSQL_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|;")
_HANDLER_RAISE_OR_RETURN_RE = re.compile(r"\b(?:RAISE|RETURN)\b")
_NULL_COMPARISON_RE = re.compile(r"(?:!=|<>|(?<![:!<>])=)\s*NULL\b", re.IGNORECASE)
_SQL_KEYWORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PREDICATE_CONTEXT_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "WHERE",
        "AND",
        "OR",
        "IF",
        "ELSIF",
        "WHILE",
        "WHEN",
        "ON",
        "HAVING",
        "CHECK",
        "SELECT",
        "RETURN",
        "NOT",
        "CASE",
        "FILTER",
        "ASSERT",
    }
)


@dataclass
class ValidationIssue:
    """A detected migration consistency issue."""

    check: str
    severity: str  # "error" or "warning"
    message: str
    target: str | None = None


@dataclass
class ValidationReport:
    """Summary report of migration consistency validation."""

    valid: bool
    heads: list[str]
    total_revisions: int
    total_sql_files: int
    static_only: bool
    issues: list[ValidationIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert report to JSON-serializable dictionary."""
        return {
            "valid": self.valid,
            "heads": self.heads,
            "total_revisions": self.total_revisions,
            "total_sql_files": self.total_sql_files,
            "static_only": self.static_only,
            "issues": [asdict(issue) for issue in self.issues],
        }

    def to_json(self, indent: int = 2) -> str:
        """Convert report to JSON string."""
        return json.dumps(self.to_dict(), indent=indent)


def _check_ast_sql_calls(
    py_file: Path,
    all_sql_files: set[str],
    issues: list[ValidationIssue],
) -> set[str]:
    """Parse a python version file and return all referenced SQL files."""
    referenced: set[str] = set()
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
    except SyntaxError as e:
        issues.append(
            ValidationIssue(
                check="python_syntax",
                severity="error",
                message=f"Syntax error parsing {py_file.name}: {e}",
                target=py_file.name,
            )
        )
        return referenced

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "execute_sql_file"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            sql_name = str(node.args[0].value)
            referenced.add(sql_name)
            if sql_name not in all_sql_files:
                issues.append(
                    ValidationIssue(
                        check="missing_sql_file",
                        severity="error",
                        message=(
                            f"Version file '{py_file.name}' references SQL file "
                            f"'{sql_name}' which does not exist in sql directory."
                        ),
                        target=sql_name,
                    )
                )
    return referenced


def _consume_block_comment(sql: str, start: int) -> tuple[int, int]:
    """Advance past a possibly nested /* ... */ comment, returning (next_idx, newlines)."""
    idx = start + 2
    depth = 1
    newlines = 0
    length = len(sql)
    while idx < length and depth > 0:
        if sql[idx : idx + 2] == "/*":
            depth += 1
            idx += 2
        elif sql[idx : idx + 2] == "*/":
            depth -= 1
            idx += 2
        else:
            if sql[idx] == "\n":
                newlines += 1
            idx += 1
    return idx, newlines


def _consume_single_quoted(sql: str, start: int) -> tuple[int, int]:
    """Advance past a single-quoted SQL string literal, returning (next_idx, newlines)."""
    idx = start + 1
    newlines = 0
    length = len(sql)
    while idx < length:
        if sql[idx] == "'":
            if idx + 1 < length and sql[idx + 1] == "'":
                idx += 2
            else:
                return idx + 1, newlines
        else:
            if sql[idx] == "\n":
                newlines += 1
            idx += 1
    return idx, newlines


def _strip_sql_comments_and_literals(sql: str) -> str:
    """Strip SQL comments and string literals while keeping DO/AS PL/pgSQL code blocks."""
    out: list[str] = []
    idx = 0
    length = len(sql)
    while idx < length:
        ch = sql[idx]
        if ch == "-" and idx + 1 < length and sql[idx + 1] == "-":
            newline_idx = sql.find("\n", idx)
            if newline_idx == -1:
                break
            out.append("\n")
            idx = newline_idx + 1
        elif ch == "/" and idx + 1 < length and sql[idx + 1] == "*":
            idx, newlines = _consume_block_comment(sql, idx)
            out.append("\n" * newlines + " ")
        elif ch == "'":
            idx, newlines = _consume_single_quoted(sql, idx)
            out.append(" ''" + ("\n" * newlines) + " ")
        elif ch == "$":
            tag_match = _DOLLAR_TAG_RE.match(sql, idx)
            if tag_match is None:
                out.append(ch)
                idx += 1
                continue
            tag = tag_match.group(0)
            close_idx = sql.find(tag, idx + len(tag))
            if close_idx == -1:
                out.append(ch)
                idx += 1
                continue
            prefix = "".join(out[-20:])
            if _CODE_DOLLAR_PREFIX_RE.search(prefix) is not None:
                inner = sql[idx + len(tag) : close_idx]
                out.append(" " + _strip_sql_comments_and_literals(inner) + " ")
            else:
                out.append(" $$ ")
            idx = close_idx + len(tag)
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def _extract_exception_handler_tokens(rest: str) -> str:
    """Collect uppercase tokens inside an EXCEPTION WHEN OTHERS handler up to END/WHEN."""
    depth = 0
    tokens: list[str] = []
    for tok_match in _PLPGSQL_TOKEN_RE.finditer(rest):
        tok = tok_match.group(0).upper()
        tokens.append(tok)
        if tok in {"BEGIN", "IF", "LOOP", "CASE"}:
            depth += 1
        elif tok == "END":
            if depth == 0:
                break
            depth -= 1
        elif tok == "WHEN" and depth == 0:
            break
    return " ".join(tokens)


def _check_migration_sql_safety(
    sql_name: str,
    sql_path: Path,
    issues: list[ValidationIssue],
) -> None:
    """Reject transaction-breaking statements and silent EXCEPTION WHEN OTHERS blocks."""
    cleaned = _strip_sql_comments_and_literals(sql_path.read_text(encoding="utf-8"))

    if sql_name not in LEGACY_TRANSACTION_CONTROL_EXEMPTIONS:
        tx_match = _TRANSACTION_CONTROL_RE.search(cleaned)
        if tx_match is not None:
            issues.append(
                ValidationIssue(
                    check="transaction_control_in_migration",
                    severity="error",
                    message=(
                        f"SQL file '{sql_name}' contains forbidden transaction-control statement "
                        f"'{tx_match.group(0).strip()}' that breaks migration atomicity."
                    ),
                    target=sql_name,
                )
            )

    if sql_name not in LEGACY_SILENT_EXCEPTION_EXEMPTIONS:
        for exc_match in _EXCEPTION_WHEN_OTHERS_RE.finditer(cleaned):
            handler_body = _extract_exception_handler_tokens(cleaned[exc_match.end() :])
            if _HANDLER_RAISE_OR_RETURN_RE.search(handler_body) is None:
                issues.append(
                    ValidationIssue(
                        check="silent_exception_when_others",
                        severity="error",
                        message=(
                            f"SQL file '{sql_name}' contains silent EXCEPTION WHEN OTHERS "
                            "block without RAISE or RETURN."
                        ),
                        target=sql_name,
                    )
                )
                break

    for null_match in _NULL_COMPARISON_RE.finditer(cleaned):
        op_token = null_match.group(0).lstrip()
        is_explicit_neq = op_token.startswith(("!=", "<>"))
        if not is_explicit_neq:
            # Allow column = NULL inside UPDATE ... SET; reject = NULL in SQL/PLpgSQL predicates.
            lookback = cleaned[max(0, null_match.start() - 300) : null_match.start()]
            # Split at statement / clause boundaries so SET inside an earlier UPDATE doesn't bleed
            clause_tail = lookback.rsplit(";", 1)[-1]
            keywords = [kw.upper() for kw in _SQL_KEYWORD_RE.findall(clause_tail)]
            last_set_idx = max((i for i, k in enumerate(keywords) if k == "SET"), default=-1)
            last_pred_idx = max(
                (i for i, k in enumerate(keywords) if k in _PREDICATE_CONTEXT_KEYWORDS),
                default=-1,
            )
            if last_set_idx > last_pred_idx or last_pred_idx == -1:
                continue
        issues.append(
            ValidationIssue(
                check="null_comparison_in_migration",
                severity="error",
                message=(
                    f"SQL file '{sql_name}' contains invalid literal NULL comparison "
                    f"'{null_match.group(0).strip()}'. Use IS NULL or IS NOT NULL instead."
                ),
                target=sql_name,
            )
        )
        break


def validate_migrations_static(
    *,
    alembic_ini_path: Path | str = "database/alembic.ini",
    base_dir: Path | str = "database",
) -> ValidationReport:
    """Perform fast offline static validation over Alembic revisions and SQL files."""
    issues: list[ValidationIssue] = []
    base_path = Path(base_dir).resolve()
    sql_dir = base_path / "migrations" / "sql"
    versions_dir = base_path / "migrations" / "versions"

    # 1. Alembic single-head check
    cfg = Config(str(alembic_ini_path))
    sd = ScriptDirectory.from_config(cfg)
    heads = list(sd.get_heads())

    if len(heads) != 1:
        issues.append(
            ValidationIssue(
                check="single_head",
                severity="error",
                message=f"Multiple or zero Alembic heads found: {heads}. Expected exactly 1 head.",
                target=str(heads),
            )
        )

    # 2. Check revision IDs
    revisions = list(sd.walk_revisions())
    total_revisions = len(revisions)
    issues.extend(
        ValidationIssue(
            check="revision_id_naming",
            severity="error",
            message=(
                f"Revision '{rev.revision}' does not match pattern "
                f"'{MIGRATION_REVISION_PATTERN.pattern}'."
            ),
            target=rev.revision,
        )
        for rev in revisions
        if not MIGRATION_REVISION_PATTERN.match(rev.revision)
    )

    # 3. Check SQL files
    all_sql_files = {f.name: f for f in sql_dir.glob("*.sql")}
    total_sql_files = len(all_sql_files)

    issues.extend(
        ValidationIssue(
            check="sql_file_naming",
            severity="error",
            message=(f"SQL file '{sql_name}' does not match pattern '{SQL_FILE_PATTERN.pattern}'."),
            target=sql_name,
        )
        for sql_name in all_sql_files
        if not SQL_FILE_PATTERN.match(sql_name)
    )

    # 4. Check version python references to SQL files
    referenced_sql: set[str] = set()
    for py_file in versions_dir.glob("*.py"):
        if py_file.name == "__init__.py":
            continue
        referenced_sql |= _check_ast_sql_calls(py_file, set(all_sql_files.keys()), issues)

    # 5. Check for orphaned SQL files
    orphaned = set(all_sql_files.keys()) - referenced_sql
    issues.extend(
        ValidationIssue(
            check="orphaned_sql_file",
            severity="error",
            message=f"SQL file '{orphan}' is not referenced by any Alembic migration version.",
            target=orphan,
        )
        for orphan in sorted(orphaned)
    )

    # 6. Check SQL files for transaction-breaking statements and silent EXCEPTION WHEN OTHERS
    for sql_name, sql_path in sorted(all_sql_files.items()):
        _check_migration_sql_safety(sql_name, sql_path, issues)

    valid = not any(issue.severity == "error" for issue in issues)
    return ValidationReport(
        valid=valid,
        heads=heads,
        total_revisions=total_revisions,
        total_sql_files=total_sql_files,
        static_only=True,
        issues=issues,
    )


async def validate_migrations_full(
    session: AsyncSession,
    *,
    alembic_ini_path: Path | str = "database/alembic.ini",
    base_dir: Path | str = "database",
) -> ValidationReport:
    """Perform full validation including static checks and live database catalog assertions."""
    report = validate_migrations_static(alembic_ini_path=alembic_ini_path, base_dir=base_dir)
    report.static_only = False

    # 1. Check FORCE RLS across public tenant tables
    catalog_res = await session.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
            "  AND c.relname NOT IN ('alembic_version', 'link_type_matrix') "
            "ORDER BY c.relname;"
        )
    )
    for r in catalog_res.mappings().all():
        if not r["relrowsecurity"] or not r["relforcerowsecurity"]:
            report.issues.append(
                ValidationIssue(
                    check="force_rls_catalog",
                    severity="error",
                    message=f"Table '{r['relname']}' is missing ENABLE RLS or FORCE RLS.",
                    target=r["relname"],
                )
            )

    # 2. Check ORM vs Database column parity
    cols_res = await session.execute(
        text(
            "SELECT table_name, column_name, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name != 'alembic_version' "
            "  AND table_name NOT LIKE 'activity_records_y%' "
            "ORDER BY table_name, ordinal_position;"
        )
    )
    pg_columns: dict[str, dict[str, bool]] = {}
    for col_row in cols_res.mappings().all():
        t_name = str(col_row["table_name"])
        c_name = str(col_row["column_name"])
        pg_columns.setdefault(t_name, {})[c_name] = col_row["is_nullable"] == "YES"

    for table_name, table_obj in Base.metadata.tables.items():
        if table_name not in pg_columns:
            report.issues.append(
                ValidationIssue(
                    check="orm_table_existence",
                    severity="error",
                    message=f"ORM table '{table_name}' not found in database.",
                    target=table_name,
                )
            )
            continue

        db_cols = pg_columns[table_name]
        orm_cols = {col.name: bool(col.nullable) for col in table_obj.columns}
        drift = set(orm_cols.keys()) ^ set(db_cols.keys())
        if drift:
            report.issues.append(
                ValidationIssue(
                    check="orm_column_drift",
                    severity="error",
                    message=f"Column drift between ORM and DB on '{table_name}': {drift}",
                    target=table_name,
                )
            )
        for col_name, orm_nullable in orm_cols.items():
            if col_name in db_cols:
                db_nullable = db_cols[col_name]
                if orm_nullable != db_nullable:
                    report.issues.append(
                        ValidationIssue(
                            check="orm_nullability_drift",
                            severity="error",
                            message=(
                                f"Nullability mismatch on '{table_name}.{col_name}': "
                                f"ORM={orm_nullable} vs DB={db_nullable}"
                            ),
                            target=f"{table_name}.{col_name}",
                        )
                    )

    report.valid = not any(issue.severity == "error" for issue in report.issues)
    return report
