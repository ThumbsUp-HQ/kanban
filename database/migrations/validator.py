# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Database migration and schema consistency validator.

Validates:
1. Linear single-head Alembic chain (no branching)
2. Strict revision ID naming (^p[0-9]_[0-9]{2}[a-z]?_[a-z0-9_]+$)
3. Paired SQL files (.up.sql and .down.sql) matching sqlfile.py with safe AST imports/calls
4. No orphaned SQL files
5. SQL static safety (no transaction control, silent EXCEPTION WHEN OTHERS, literal NULL
   comparisons, SECURITY DEFINER without SET search_path, or .up.sql GRANT ... TO PUBLIC).
   Note: verifying historical applied migrations were not edited requires git diff or hash
   comparison outside this offline validator.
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

_ImportAllowKey = tuple[str | None, tuple[tuple[str, str | None], ...]]
_ALLOWED_MIGRATION_IMPORTS: Final[frozenset[_ImportAllowKey]] = frozenset(
    {
        ("__future__", (("annotations", None),)),
        ("collections.abc", (("Sequence", None),)),
        ("database.migrations.sqlfile", (("execute_sql_file", None),)),
    }
)
_CODE_PREFIX_TAIL_CHARS: Final[int] = 128
_DO_LANGUAGE_KEYWORD_COUNT: Final[int] = 3
_FORBIDDEN_CALL_NAMES: Final[frozenset[str]] = frozenset(
    {"eval", "exec", "__import__", "compile", "open"}
)
_DOLLAR_TAG_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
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
_HANDLER_RAISE_OR_RETURN_RE = re.compile(
    r"\bRETURN\b|\bRAISE\b(?!\s+(?:NOTICE|INFO|WARNING|LOG|DEBUG)\b)",
    re.IGNORECASE,
)
_NULL_COMPARISON_RE = re.compile(r"(?:!=|<>|(?<![:!<>])=)\s*NULL\b", re.IGNORECASE)
_SQL_KEYWORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FUNC_STMT_RE = re.compile(
    r"\b(?:CREATE(?:\s+OR\s+REPLACE)?|ALTER)\s+FUNCTION\b",
    re.IGNORECASE,
)
_SECURITY_DEFINER_RE = re.compile(r"\bSECURITY\s+DEFINER\b", re.IGNORECASE)
_SET_SEARCH_PATH_RE = re.compile(r"\bSET\s+search_path\b", re.IGNORECASE)
_GRANT_TO_PUBLIC_RE = re.compile(r"\bGRANT\b[^;]*\bTO\b[^;]*\bPUBLIC\b", re.IGNORECASE)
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


def _validate_ast_call(
    node: ast.Call,
    py_file: Path,
    all_sql_files: set[str],
    issues: list[ValidationIssue],
) -> str | None:
    """Validate a single AST Call node; return referenced SQL filename if valid."""
    if isinstance(node.func, ast.Name) and node.func.id == "execute_sql_file":
        if (
            len(node.args) != 1
            or node.keywords
            or not isinstance(node.args[0], ast.Constant)
            or not isinstance(node.args[0].value, str)
        ):
            issues.append(
                ValidationIssue(
                    check="unsafe_migration_call",
                    severity="error",
                    message=(
                        f"Version file '{py_file.name}' calls execute_sql_file() "
                        "without a single literal filename string."
                    ),
                    target=py_file.name,
                )
            )
            return None
        sql_name = node.args[0].value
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
        return sql_name

    if (
        isinstance(node.func, ast.Attribute) and node.func.attr in {"execute", "execute_sql_file"}
    ) or (isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALL_NAMES):
        issues.append(
            ValidationIssue(
                check="unsafe_migration_call",
                severity="error",
                message=(
                    f"Version file '{py_file.name}' contains forbidden call "
                    f"'{ast.unparse(node.func)}()'."
                ),
                target=py_file.name,
            )
        )
    return None


def _check_ast_sql_calls(
    py_file: Path,
    all_sql_files: set[str],
    issues: list[ValidationIssue],
) -> set[str]:
    """Parse a python version file, enforce safe imports/calls, and return referenced SQL files."""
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
        if isinstance(node, ast.Import):
            imported = ", ".join(alias.name for alias in node.names)
            issues.append(
                ValidationIssue(
                    check="unsafe_migration_import",
                    severity="error",
                    message=f"Version file '{py_file.name}' uses forbidden import: {imported}",
                    target=py_file.name,
                )
            )
        elif isinstance(node, ast.ImportFrom):
            key = (node.module, tuple((alias.name, alias.asname) for alias in node.names))
            if node.level != 0 or key not in _ALLOWED_MIGRATION_IMPORTS:
                issues.append(
                    ValidationIssue(
                        check="unsafe_migration_import",
                        severity="error",
                        message=(
                            f"Version file '{py_file.name}' uses forbidden import from "
                            f"'{node.module}'."
                        ),
                        target=py_file.name,
                    )
                )
        elif isinstance(node, ast.Call):
            sql_name = _validate_ast_call(node, py_file, all_sql_files, issues)
            if sql_name is not None:
                referenced.add(sql_name)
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


def _consume_single_quoted(sql: str, start: int, *, allow_backslash: bool) -> tuple[int, int]:
    """Advance past a single-quoted or E'...' SQL string literal, returning (next_idx, newlines)."""
    idx = start + 1
    newlines = 0
    length = len(sql)
    while idx < length:
        if allow_backslash and sql[idx] == "\\":
            if idx + 1 < length:
                if sql[idx + 1] == "\n":
                    newlines += 1
                idx += 2
            else:
                return idx + 1, newlines
        elif sql[idx] == "'":
            if idx + 1 < length and sql[idx + 1] == "'":
                idx += 2
            else:
                return idx + 1, newlines
        else:
            if sql[idx] == "\n":
                newlines += 1
            idx += 1
    return idx, newlines


def _consume_double_quoted(sql: str, start: int) -> tuple[int, int]:
    """Advance past a double-quoted SQL identifier, returning (next_idx, newlines)."""
    idx = start + 1
    newlines = 0
    length = len(sql)
    while idx < length:
        if sql[idx] == '"':
            if idx + 1 < length and sql[idx + 1] == '"':
                idx += 2
            else:
                return idx + 1, newlines
        else:
            if sql[idx] == "\n":
                newlines += 1
            idx += 1
    return idx, newlines


def _is_code_dollar_prefix(out: list[str]) -> bool:
    """Return True if the trailing tokens before a dollar-quoted literal expect executable SQL."""
    chunks: list[str] = []
    collected = 0
    for piece in reversed(out):
        chunks.append(piece)
        collected += len(piece)
        if collected >= _CODE_PREFIX_TAIL_CHARS:
            break
    tail = "".join(reversed(chunks)).rstrip()
    keywords = [kw.upper() for kw in _SQL_KEYWORD_RE.findall(tail)]
    if not keywords:
        return False
    # Check that no punctuation separates the keyword from the dollar tag (e.g. 'AS $$', 'DO $$',
    # 'EXECUTE $q$', or 'DO LANGUAGE plpgsql $$').
    if not tail.upper().endswith(keywords[-1]):
        return False
    last_kw = keywords[-1]
    if last_kw in {"DO", "AS", "EXECUTE"}:
        return True
    return (
        len(keywords) >= _DO_LANGUAGE_KEYWORD_COUNT
        and keywords[-3] == "DO"
        and keywords[-2] == "LANGUAGE"
    )


def _consume_dollar_quoted(
    sql: str,
    idx: int,
    out: list[str],
    *,
    recurse_code_blocks: bool,
) -> tuple[str, int]:
    """Consume a dollar-quoted literal or recurse into DO/AS/EXECUTE PL/pgSQL code blocks."""
    tag_match = _DOLLAR_TAG_RE.match(sql, idx)
    if tag_match is None:
        return sql[idx], idx + 1
    tag = tag_match.group(0)
    close_idx = sql.find(tag, idx + len(tag))
    if close_idx == -1:
        return sql[idx], idx + 1
    if recurse_code_blocks and _is_code_dollar_prefix(out):
        inner = sql[idx + len(tag) : close_idx]
        rendered = _strip_sql_comments_and_literals(inner, recurse_code_blocks=True)
        return f" {rendered} ", close_idx + len(tag)
    return " $$ ", close_idx + len(tag)


def _is_escape_string_start(sql: str, idx: int) -> bool:
    """Return True when sql[idx:] begins an E'...' escape string literal."""
    if sql[idx] not in {"e", "E"} or idx + 1 >= len(sql) or sql[idx + 1] != "'":
        return False
    prev = sql[idx - 1] if idx > 0 else " "
    return not (prev.isalnum() or prev in {"_", "$"})


def _strip_sql_comments_and_literals(sql: str, *, recurse_code_blocks: bool = True) -> str:
    """Strip SQL comments, string literals, and quoted identifiers.

    When recurse_code_blocks is True, DO/AS/EXECUTE dollar-quoted PL/pgSQL bodies are parsed
    recursively; when False, every dollar-quoted literal is collapsed to ``$$`` for flat
    statement-level scanning.
    """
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
        elif _is_escape_string_start(sql, idx):
            idx, newlines = _consume_single_quoted(sql, idx + 1, allow_backslash=True)
            out.append(" ''" + ("\n" * newlines) + " ")
        elif ch == "'":
            idx, newlines = _consume_single_quoted(sql, idx, allow_backslash=False)
            out.append(" ''" + ("\n" * newlines) + " ")
        elif ch == '"':
            idx, newlines = _consume_double_quoted(sql, idx)
            out.append(" _ident_" + ("\n" * newlines) + " ")
        elif ch == "$":
            token, idx = _consume_dollar_quoted(
                sql, idx, out, recurse_code_blocks=recurse_code_blocks
            )
            out.append(token)
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def _extract_exception_handler_tokens(rest: str) -> str:
    """Collect uppercase tokens inside an EXCEPTION WHEN OTHERS handler up to END/WHEN."""
    raw_tokens = [m.group(0).upper() for m in _PLPGSQL_TOKEN_RE.finditer(rest)]
    depth = 0
    tokens: list[str] = []
    prev_tok = ""
    total = len(raw_tokens)
    for idx, tok in enumerate(raw_tokens):
        tokens.append(tok)
        if tok == "BEGIN":
            depth += 1
        elif tok in {"LOOP", "CASE"}:
            if prev_tok != "END":
                depth += 1
        elif tok == "IF":
            next1 = raw_tokens[idx + 1] if idx + 1 < total else ""
            next2 = raw_tokens[idx + 2] if idx + 2 < total else ""
            is_exists = next1 == "EXISTS" or (next1 == "NOT" and next2 == "EXISTS")
            if prev_tok != "END" and not is_exists:
                depth += 1
        elif tok == "END":
            if depth == 0:
                break
            depth -= 1
        elif tok == "WHEN" and depth == 0:
            break
        prev_tok = tok
    return " ".join(tokens)


def _check_secdef_and_public_grants(
    sql_name: str,
    flat: str,
    issues: list[ValidationIssue],
) -> None:
    """Flag SECURITY DEFINER missing SET search_path and .up.sql GRANT ... TO PUBLIC."""
    for stmt in flat.split(";"):
        if (
            _FUNC_STMT_RE.search(stmt) is not None
            and _SECURITY_DEFINER_RE.search(stmt) is not None
            and _SET_SEARCH_PATH_RE.search(stmt) is None
        ):
            issues.append(
                ValidationIssue(
                    check="security_definer_missing_search_path",
                    severity="error",
                    message=(
                        f"SQL file '{sql_name}' defines or alters a SECURITY DEFINER function "
                        "without pinning SET search_path."
                    ),
                    target=sql_name,
                )
            )
            break

    if sql_name.endswith(".up.sql"):
        grant_pub = _GRANT_TO_PUBLIC_RE.search(flat)
        if grant_pub is not None:
            issues.append(
                ValidationIssue(
                    check="grant_to_public_in_migration",
                    severity="error",
                    message=(
                        f"SQL file '{sql_name}' grants privileges TO PUBLIC: "
                        f"'{grant_pub.group(0).strip()}'."
                    ),
                    target=sql_name,
                )
            )


def _check_migration_sql_safety(
    sql_name: str,
    sql_path: Path,
    issues: list[ValidationIssue],
) -> None:
    """Reject unsafe SQL patterns across migration files."""
    raw_sql = sql_path.read_text(encoding="utf-8")
    cleaned = _strip_sql_comments_and_literals(raw_sql, recurse_code_blocks=True)
    flat = _strip_sql_comments_and_literals(raw_sql, recurse_code_blocks=False)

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
                            "block without RAISE (non-NOTICE/INFO/WARNING/LOG/DEBUG) or RETURN."
                        ),
                        target=sql_name,
                    )
                )
                break

    for null_match in _NULL_COMPARISON_RE.finditer(cleaned):
        op_token = null_match.group(0).lstrip()
        is_explicit_neq = op_token.startswith(("!=", "<>"))
        if not is_explicit_neq:
            # Allow column = NULL inside UPDATE ... SET; reject = NULL elsewhere in the statement.
            lookback = cleaned[max(0, null_match.start() - 300) : null_match.start()]
            clause_tail = lookback.rsplit(";", 1)[-1]
            keywords = [kw.upper() for kw in _SQL_KEYWORD_RE.findall(clause_tail)]
            last_set_idx = max((i for i, k in enumerate(keywords) if k == "SET"), default=-1)
            last_pred_idx = max(
                (i for i, k in enumerate(keywords) if k in _PREDICATE_CONTEXT_KEYWORDS),
                default=-1,
            )
            if last_set_idx > last_pred_idx:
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

    _check_secdef_and_public_grants(sql_name, flat, issues)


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
