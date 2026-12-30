# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""PostgreSQL 4-verdict `pgrls` catalog & SQL-vs-Python capability prover (KAN-855, KAN-912).

Security and Layering Contract:
- This module imports `kanban.security.rls_bridge` and `kanban.security.permissions`, so it
  MUST NOT be re-exported from `kanban/security/lemmas/__init__.py` (preserving
  `mcp -/-> database` in `import-linter` and zero `database`/`mcp` AST imports in `lemmas/`).
- Evaluates every non-exempt `public` table/partition into a 4-valued verdict:
  `PROVEN`, `LEAK`, `POSSIBLE`, or `UNKNOWN` using a strict SQL-boolean recursive-descent
  AST parser (`OR` lowest -> `AND` -> `NOT` -> parens/atoms).
- Executes `SAVEPOINT`-isolated live equivalence probes under `SET LOCAL ROLE kanban_app`
  (`FORCE ROW LEVEL SECURITY` active) verifying `LEM_PYTHON_SQL_CAPABILITY_EQUIVALENCE`
  with zero persistent database mutations.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kanban.api.deps import PrincipalContext
from kanban.security.lemmas.primitives import Capability, CredentialBoundary
from kanban.security.permissions import evaluate_capabilities
from kanban.security.rls_bridge import RLSContext, bind_rls_context, inspect_rls_catalog

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession


class _PolicyEntryProto(Protocol):
    @property
    def policy_name(self) -> str: ...
    @property
    def permissive(self) -> bool: ...
    @property
    def roles(self) -> tuple[str, ...]: ...
    @property
    def cmd(self) -> str: ...
    @property
    def qual(self) -> str | None: ...
    @property
    def with_check(self) -> str | None: ...


class _TableSnapshotProto(Protocol):
    @property
    def table_name(self) -> str: ...
    @property
    def owner_role(self) -> str: ...
    @property
    def row_security_enabled(self) -> bool: ...
    @property
    def force_row_security(self) -> bool: ...
    @property
    def is_partition(self) -> bool: ...
    @property
    def parent_table(self) -> str | None: ...
    @property
    def has_workspace_id(self) -> bool: ...
    @property
    def workspace_id_nullable(self) -> bool: ...
    @property
    def is_exempt(self) -> bool: ...
    @property
    def kanban_app_privileges(self) -> tuple[str, ...]: ...
    @property
    def app_rls_reader_privileges(self) -> tuple[str, ...]: ...
    @property
    def policies(self) -> Sequence[_PolicyEntryProto]: ...


class _RoleSnapshotProto(Protocol):
    @property
    def role_name(self) -> str: ...
    @property
    def is_superuser(self) -> bool: ...
    @property
    def can_bypass_rls(self) -> bool: ...
    @property
    def can_create_role(self) -> bool: ...
    @property
    def member_of(self) -> tuple[str, ...]: ...


class _SecDefSnapshotProto(Protocol):
    @property
    def schema_name(self) -> str: ...
    @property
    def func_name(self) -> str: ...
    @property
    def identity_args(self) -> str: ...
    @property
    def pinned_search_path(self) -> bool: ...
    @property
    def public_can_execute(self) -> bool: ...
    @property
    def execute_roles(self) -> tuple[str, ...]: ...
    @property
    def return_columns(self) -> tuple[str, ...]: ...
    @property
    def secret_return_columns(self) -> tuple[str, ...]: ...
    @property
    def prosrc_has_auth_guard(self) -> bool: ...


class _ExposedViewProto(Protocol):
    @property
    def schema_name(self) -> str: ...
    @property
    def view_name(self) -> str: ...
    @property
    def owner_role(self) -> str: ...
    @property
    def owner_bypasses_rls(self) -> bool: ...
    @property
    def security_invoker(self) -> bool: ...
    @property
    def app_accessible(self) -> bool: ...
    @property
    def relkind(self) -> str: ...


class _CatalogSnapshotProto(Protocol):
    @property
    def tables(self) -> Sequence[_TableSnapshotProto]: ...
    @property
    def roles(self) -> Sequence[_RoleSnapshotProto]: ...
    @property
    def security_definer_functions(self) -> Sequence[_SecDefSnapshotProto]: ...
    @property
    def views(self) -> Sequence[_ExposedViewProto]: ...


__all__ = [
    "PGRLS_REPORT_SCHEMA_VERSION",
    "RlsEquivalenceProbeResult",
    "RlsEquivalenceReport",
    "RlsTableProof",
    "RlsVerdict",
    "evaluate_catalog_snapshot",
    "verify_rls_catalog_equivalence",
]

PGRLS_REPORT_SCHEMA_VERSION: Final[str] = "kb-pgrls-audit/v1"
_APP_TARGET_ROLES: Final[frozenset[str]] = frozenset(
    {"public", "kanban_app", "app_rls_reader", "kanban_relay", "kanban_agent_runtime"}
)
_ISOLATED_OWNER_ROLES: Final[frozenset[str]] = frozenset({"kb_auth_owner", "kb_infra_owner"})
_PRIVILEGED_VIEW_OWNERS: Final[frozenset[str]] = frozenset(
    {"kb_auth_owner", "kb_infra_owner", "kanban_migrator", "kanban_relay"}
)
_CAPABILITY_GATED_OBJECT_TABLES: Final[frozenset[str]] = frozenset(
    {"objects", "projects", "issues", "docs", "pages", "stickies", "views", "attachments"}
)
_ALLOWED_ATTACHMENT_CAPABILITY_MASKS: Final[frozenset[int]] = frozenset({1, 3, 5, 64, 128})
_ATTACHMENT_CAPABILITY_MASKS_BY_CMD: Final[dict[tuple[str, str], frozenset[int]]] = {
    ("SELECT", "USING"): frozenset({1}),
    ("INSERT", "WITH CHECK"): frozenset({3, 5}),
    ("UPDATE", "USING"): frozenset({1, 3, 5}),
    ("UPDATE", "WITH CHECK"): frozenset({3, 5}),
    ("DELETE", "USING"): frozenset({1, 3, 5, 64, 128}),
    ("ALL", "USING"): frozenset({1, 3, 5, 64, 128}),
    ("ALL", "WITH CHECK"): frozenset({1, 3, 5, 64, 128}),
}
_ALLOWLISTED_LOGIN_HASH_RPCS: Final[frozenset[tuple[str, str, str]]] = frozenset(
    {
        ("kb_auth", "local_get_credential", "p_username text"),
        ("kb_auth", "local_get_credential_by_principal", "p_principal_id uuid"),
        ("public", "lookup_oauth_client_for_token_auth", "p_client_uuid uuid"),
    }
)
_PRIVILEGED_NULL_WS_ROLES: Final[frozenset[str]] = frozenset({"SERVER_ADMIN", "WORKSPACE_ADMIN"})
_ALL_REQUIRED_DB_ROLES: Final[tuple[str, ...]] = (
    "kanban_app",
    "app_rls_reader",
    "kanban_relay",
    "kanban_agent_runtime",
    "kb_auth_owner",
    "kb_infra_owner",
    "kanban_migrator",
)
_NON_BYPASS_DB_ROLES: Final[frozenset[str]] = frozenset(
    {
        "kanban_app",
        "app_rls_reader",
        "kanban_relay",
        "kanban_agent_runtime",
        "kb_auth_owner",
        "kb_infra_owner",
    }
)
_ALLOWED_ROLE_MEMBERSHIPS: Final[dict[str, frozenset[str]]] = {
    "kanban_app": frozenset({"app_rls_reader"}),
    "app_rls_reader": frozenset(),
    "kanban_relay": frozenset(),
    "kanban_agent_runtime": frozenset(),
    "kb_auth_owner": frozenset(),
    "kb_infra_owner": frozenset(),
}
_FORBIDDEN_MIGRATOR_MEMBERSHIPS: Final[frozenset[str]] = frozenset(
    {"pg_execute_server_program", "pg_read_server_files", "pg_write_server_files"}
)
_WRITE_PRIVILEGES: Final[frozenset[str]] = frozenset({"INSERT", "UPDATE", "DELETE"})
_CRUD_COMMANDS: Final[tuple[str, ...]] = ("SELECT", "INSERT", "UPDATE", "DELETE")
_MAX_PARTITION_ANCESTOR_DEPTH: Final[int] = 16
_UNBOUND_PROBE_TABLES: Final[tuple[str, ...]] = (
    "workspaces",
    "objects",
    "projects",
    "issues",
    "docs",
    "pages",
    "stickies",
    "views",
    "attachments",
    "notifications",
)


class RlsVerdict(StrEnum):
    """4-valued PostgreSQL RLS verification verdict."""

    PROVEN = "PROVEN"
    LEAK = "LEAK"
    POSSIBLE = "POSSIBLE"
    UNKNOWN = "UNKNOWN"


_VERDICT_SEVERITY: Final[dict[RlsVerdict, int]] = {
    RlsVerdict.PROVEN: 0,
    RlsVerdict.UNKNOWN: 1,
    RlsVerdict.POSSIBLE: 2,
    RlsVerdict.LEAK: 3,
}


def _worst_verdict(current: RlsVerdict, candidate: RlsVerdict) -> RlsVerdict:
    if _VERDICT_SEVERITY[candidate] > _VERDICT_SEVERITY[current]:
        return candidate
    return current


@dataclass(frozen=True, slots=True)
class RlsTableProof:
    """Per-table RLS proof verdict and diagnostic evidence."""

    table_name: str
    verdict: RlsVerdict
    is_partition: bool
    parent_table: str | None
    is_isolated_owner_table: bool
    row_security_enabled: bool
    force_row_security: bool
    has_restrictive_workspace_guard: bool
    permissive_or_widening_detected: bool
    update_using_with_check_symmetric: bool
    unbound_workspace_leak_detected: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize table proof into JSON-compatible dictionary."""
        return {
            "table_name": self.table_name,
            "verdict": self.verdict.value,
            "is_partition": self.is_partition,
            "parent_table": self.parent_table,
            "is_isolated_owner_table": self.is_isolated_owner_table,
            "row_security_enabled": self.row_security_enabled,
            "force_row_security": self.force_row_security,
            "has_restrictive_workspace_guard": self.has_restrictive_workspace_guard,
            "permissive_or_widening_detected": self.permissive_or_widening_detected,
            "update_using_with_check_symmetric": self.update_using_with_check_symmetric,
            "unbound_workspace_leak_detected": self.unbound_workspace_leak_detected,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class RlsEquivalenceProbeResult:
    """Result of a single `SAVEPOINT` SQL-vs-Python capability equivalence probe."""

    probe_name: str
    passed: bool
    sql_visible: bool
    python_has_view: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize equivalence probe result into JSON-compatible dictionary."""
        return {
            "probe_name": self.probe_name,
            "passed": self.passed,
            "sql_visible": self.sql_visible,
            "python_has_view": self.python_has_view,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class RlsEquivalenceReport:
    """Complete `kb-pgrls-audit/v1` audit report across catalog and equivalence probes."""

    overall_verdict: RlsVerdict
    all_proven: bool
    counts: dict[str, int]
    role_violations: tuple[str, ...]
    secdef_violations: tuple[str, ...]
    exposed_view_violations: tuple[str, ...]
    tables: tuple[RlsTableProof, ...]
    equivalence_probes_executed: bool
    equivalence_probes: tuple[RlsEquivalenceProbeResult, ...]
    schema_version: str = PGRLS_REPORT_SCHEMA_VERSION

    @property
    def exit_code(self) -> int:
        """Return CLI exit code: 0 iff all checks evaluate to PROVEN, else 2."""
        return 0 if self.all_proven else 2

    def to_dict(self) -> dict[str, Any]:
        """Serialize full report into `kb-pgrls-audit/v1` JSON dictionary."""
        return {
            "schema_version": self.schema_version,
            "overall_verdict": self.overall_verdict.value,
            "all_proven": self.all_proven,
            "counts": dict(self.counts),
            "role_violations": list(self.role_violations),
            "secdef_violations": list(self.secdef_violations),
            "exposed_view_violations": list(self.exposed_view_violations),
            "equivalence_probes_executed": self.equivalence_probes_executed,
            "equivalence_probes": [p.to_dict() for p in self.equivalence_probes],
            "tables": [t.to_dict() for t in self.tables],
        }

    def to_json(self) -> str:
        """Format deterministic sorted-key JSON output."""
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def format_lines(self) -> str:
        """Render human-readable prefixed status output for `kanban-ctl db audit-rls`."""
        icon = "✅" if self.all_proven else "❌"
        lines: list[str] = [
            (
                f"{icon} pgrls overall_verdict={self.overall_verdict.value} "
                f"PROVEN={self.counts.get('PROVEN', 0)} "
                f"LEAK={self.counts.get('LEAK', 0)} "
                f"POSSIBLE={self.counts.get('POSSIBLE', 0)} "
                f"UNKNOWN={self.counts.get('UNKNOWN', 0)} "
                f"EXEMPT={self.counts.get('EXEMPT', 0)}"
            )
        ]
        lines.extend(f"❌ role_violation: {rv}" for rv in self.role_violations)
        lines.extend(f"❌ secdef_violation: {sv}" for sv in self.secdef_violations)
        lines.extend(f"❌ view_violation: {vv}" for vv in self.exposed_view_violations)
        for tp in self.tables:
            if tp.verdict != RlsVerdict.PROVEN:
                joined = "; ".join(tp.reasons) if tp.reasons else tp.verdict.value
                lines.append(f"❌ table {tp.table_name}: {tp.verdict.value} ({joined})")
        if self.equivalence_probes_executed:
            passed_cnt = sum(1 for p in self.equivalence_probes if p.passed)
            total_cnt = len(self.equivalence_probes)
            eq_icon = "✅" if passed_cnt == total_cnt else "❌"
            lines.append(f"{eq_icon} equivalence_probes: {passed_cnt}/{total_cnt} passed")
            lines.extend(
                f"❌ probe {ep.probe_name}: {ep.detail}"
                for ep in self.equivalence_probes
                if not ep.passed
            )
        return "\n".join(lines) + "\n"


# =============================================================================
# Strict SQL-Boolean Lexer & Recursive-Descent Parser
# Precedence: OR (lowest) -> AND -> NOT -> Postfix/Parens/Atoms (highest)
# =============================================================================

_TokenKind = Literal["LPAREN", "RPAREN", "STRING", "WORD", "NUMBER", "OP"]


@dataclass(frozen=True, slots=True)
class _SqlToken:
    kind: _TokenKind
    value: str


class _SqlPredicateParseError(ValueError):
    """Raised when a SQL RLS policy predicate contains comments or malformed syntax."""


@dataclass(frozen=True, slots=True)
class _BoolOr:
    items: tuple[_BoolNode, ...]


@dataclass(frozen=True, slots=True)
class _BoolAnd:
    items: tuple[_BoolNode, ...]


@dataclass(frozen=True, slots=True)
class _BoolNot:
    operand: _BoolNode


@dataclass(frozen=True, slots=True)
class _BoolAtom:
    tokens: tuple[_SqlToken, ...]


@dataclass(frozen=True, slots=True)
class _BoolRejected:
    reason: str


_BoolNode = _BoolOr | _BoolAnd | _BoolNot | _BoolAtom | _BoolRejected

_TWO_CHAR_OPS: Final[frozenset[str]] = frozenset({"::", "<>", "!=", "<=", ">="})
_SINGLE_CHAR_OPS: Final[frozenset[str]] = frozenset(
    {"=", "<", ">", ",", ".", "[", "]", "+", "-", "*", "/"}
)
_COMPARISON_WORDS: Final[frozenset[str]] = frozenset(
    {"is", "in", "exists", "between", "like", "ilike"}
)
_COMPARISON_OPS: Final[frozenset[str]] = frozenset({"=", "<>", "!=", "<", ">", "<=", ">="})
_FORBIDDEN_GUARD_FUNCS: Final[frozenset[str]] = frozenset(
    {"coalesce", "case", "nullif", "greatest", "least"}
)


def _scan_sql_string_literal(
    raw: str,
    start_idx: int,
    prev_tokens: Sequence[_SqlToken],
) -> tuple[_SqlToken, int]:
    if prev_tokens and prev_tokens[-1].kind == "WORD" and prev_tokens[-1].value in ("e", "b", "x"):
        msg = "escaped/prefixed string literal forbidden in RLS policy predicate"
        raise _SqlPredicateParseError(msg)
    buf: list[str] = []
    idx = start_idx + 1
    limit = len(raw)
    while idx < limit:
        if raw[idx] == "'":
            if idx + 1 < limit and raw[idx + 1] == "'":
                buf.append("'")
                idx += 2
                continue
            return _SqlToken("STRING", "".join(buf)), idx + 1
        buf.append(raw[idx])
        idx += 1
    msg = "unterminated string literal"
    raise _SqlPredicateParseError(msg)


def _scan_sql_number_or_word(raw: str, start_idx: int) -> tuple[_SqlToken, int]:
    limit = len(raw)
    idx = start_idx
    if raw[idx].isdigit():
        while idx < limit and raw[idx].isdigit():
            idx += 1
        if idx < limit and (raw[idx].isalpha() or raw[idx] == "_"):
            msg = "invalid numeric identifier"
            raise _SqlPredicateParseError(msg)
        return _SqlToken("NUMBER", raw[start_idx:idx]), idx
    while idx < limit and (raw[idx].isalnum() or raw[idx] == "_"):
        idx += 1
    return _SqlToken("WORD", raw[start_idx:idx].lower()), idx


def _tokenize_sql_bool(raw: str) -> tuple[_SqlToken, ...]:
    """Tokenize a PostgreSQL `pg_policies` expression, rejecting comments and hostile escapes."""
    tokens: list[_SqlToken] = []
    idx = 0
    limit = len(raw)
    while idx < limit:
        ch = raw[idx]
        if ord(ch) < 0x20 and ch not in ("\t", "\n", "\r"):  # noqa: PLR2004
            msg = "control character in SQL predicate"
            raise _SqlPredicateParseError(msg)
        if ch.isspace():
            idx += 1
            continue
        if raw.startswith(("--", "/*", "*/"), idx):
            msg = "SQL comment forbidden in RLS policy predicate"
            raise _SqlPredicateParseError(msg)
        if ch in ("(", ")"):
            tokens.append(_SqlToken("LPAREN" if ch == "(" else "RPAREN", ch))
            idx += 1
            continue
        if ch == "'":
            str_tok, idx = _scan_sql_string_literal(raw, idx, tokens)
            tokens.append(str_tok)
            continue
        if idx + 1 < limit and raw[idx : idx + 2] in _TWO_CHAR_OPS:
            tokens.append(_SqlToken("OP", raw[idx : idx + 2]))
            idx += 2
            continue
        if ch in _SINGLE_CHAR_OPS:
            tokens.append(_SqlToken("OP", ch))
            idx += 1
            continue
        if ch.isalnum() or ch == "_":
            tok, idx = _scan_sql_number_or_word(raw, idx)
            tokens.append(tok)
            continue
        msg = f"unsupported SQL token character {ch!r}"
        raise _SqlPredicateParseError(msg)
    return tuple(tokens)


def _find_matching_rparen(tokens: Sequence[_SqlToken], open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(tokens)):
        if tokens[idx].kind == "LPAREN":
            depth += 1
        elif tokens[idx].kind == "RPAREN":
            depth -= 1
            if depth == 0:
                return idx
    msg = "unbalanced opening parenthesis"
    raise _SqlPredicateParseError(msg)


def _slice_looks_boolean(inner: Sequence[_SqlToken]) -> bool:
    """Return True if token slice represents a boolean predicate rather than a scalar operand."""
    if not inner:
        return False
    if len(inner) == 1 and inner[0].kind == "WORD" and inner[0].value in ("true", "false", "null"):
        return True
    depth = 0
    for tok in inner:
        if tok.kind == "LPAREN":
            depth += 1
        elif tok.kind == "RPAREN":
            depth -= 1
        elif depth == 0:
            if tok.kind == "WORD" and (
                tok.value in ("and", "or", "not") or tok.value in _COMPARISON_WORDS
            ):
                return True
            if tok.kind == "OP" and tok.value in _COMPARISON_OPS:
                return True
    return (
        len(inner) >= 3  # noqa: PLR2004
        and inner[0].kind == "WORD"
        and inner[0].value.startswith(("app_", "kb_", "cardinality", "pg_"))
    )


class _SqlBoolParser:
    """Recursive-descent SQL boolean expression parser (`OR` -> `AND` -> `NOT` -> primary)."""

    __slots__ = ("_pos", "_tokens")

    def __init__(self, tokens: Sequence[_SqlToken]) -> None:
        self._tokens = tuple(tokens)
        self._pos = 0

    def parse(self) -> _BoolNode:
        if not self._tokens:
            msg = "empty SQL predicate"
            raise _SqlPredicateParseError(msg)
        node = self._parse_or()
        if self._pos != len(self._tokens):
            msg = f"unexpected trailing token {self._tokens[self._pos]!r}"
            raise _SqlPredicateParseError(msg)
        return node

    def _match_word(self, expected: str) -> bool:
        if (
            self._pos < len(self._tokens)
            and self._tokens[self._pos].kind == "WORD"
            and self._tokens[self._pos].value == expected
        ):
            self._pos += 1
            return True
        return False

    def _parse_or(self) -> _BoolNode:
        items: list[_BoolNode] = [self._parse_and()]
        while self._match_word("or"):
            items.append(self._parse_and())
        return items[0] if len(items) == 1 else _BoolOr(tuple(items))

    def _parse_and(self) -> _BoolNode:
        items: list[_BoolNode] = [self._parse_not()]
        while self._match_word("and"):
            items.append(self._parse_not())
        return items[0] if len(items) == 1 else _BoolAnd(tuple(items))

    def _parse_not(self) -> _BoolNode:
        if self._match_word("not"):
            return _BoolNot(self._parse_not())
        return self._parse_primary()

    @staticmethod
    def _step_top_level_atom_word(
        word: str,
        case_depth: int,
        *,
        between_pending: bool,
    ) -> tuple[int, bool, bool]:
        if word == "case":
            return case_depth + 1, between_pending, False
        if word == "end" and case_depth > 0:
            return case_depth - 1, between_pending, False
        if case_depth > 0:
            return case_depth, between_pending, False
        if word == "between":
            return case_depth, True, False
        if word == "and" and between_pending:
            return case_depth, False, False
        return case_depth, between_pending, word in ("and", "or")

    def _consume_atom_tokens(self) -> tuple[_SqlToken, ...]:
        start = self._pos
        paren_depth = 0
        case_depth = 0
        between_pending = False
        while self._pos < len(self._tokens):
            tok = self._tokens[self._pos]
            if tok.kind == "LPAREN":
                paren_depth += 1
            elif tok.kind == "RPAREN":
                if paren_depth == 0:
                    break
                paren_depth -= 1
            elif paren_depth == 0 and tok.kind == "WORD":
                case_depth, between_pending, should_break = self._step_top_level_atom_word(
                    tok.value,
                    case_depth,
                    between_pending=between_pending,
                )
                if should_break:
                    break
            self._pos += 1
        if paren_depth != 0 or case_depth != 0 or self._pos == start:
            msg = "unterminated or empty SQL atom"
            raise _SqlPredicateParseError(msg)
        return self._tokens[start : self._pos]

    def _parse_primary(self) -> _BoolNode:
        if self._pos >= len(self._tokens):
            msg = "unexpected end of SQL predicate"
            raise _SqlPredicateParseError(msg)

        if self._tokens[self._pos].kind == "LPAREN":
            close_idx = _find_matching_rparen(self._tokens, self._pos)
            inner_slice = self._tokens[self._pos + 1 : close_idx]
            if not inner_slice:
                msg = "empty parenthesized expression"
                raise _SqlPredicateParseError(msg)
            first_inner = inner_slice[0]
            if not (first_inner.kind == "WORD" and first_inner.value == "select"):
                after_tok = (
                    self._tokens[close_idx + 1] if close_idx + 1 < len(self._tokens) else None
                )
                if (
                    after_tok is None
                    or after_tok.kind == "RPAREN"
                    or (after_tok.kind == "WORD" and after_tok.value in ("and", "or"))
                ):
                    inner_node = _SqlBoolParser(inner_slice).parse()
                    self._pos = close_idx + 1
                    return inner_node
                if _slice_looks_boolean(inner_slice):
                    self._consume_atom_tokens()
                    return _BoolRejected("postfix operator on boolean subexpression")

        atom_tokens = self._consume_atom_tokens()
        return _BoolAtom(atom_tokens)


def _strip_public_prefix(tokens: Sequence[_SqlToken]) -> tuple[_SqlToken, ...]:
    """Strip explicit `public.` schema qualifiers while keeping all table qualifiers intact."""
    out: list[_SqlToken] = []
    idx = 0
    limit = len(tokens)
    while idx < limit:
        prev_is_dot = idx > 0 and tokens[idx - 1].kind == "OP" and tokens[idx - 1].value == "."
        if (
            not prev_is_dot
            and idx + 2 < limit
            and tokens[idx].kind == "WORD"
            and tokens[idx].value == "public"
            and tokens[idx + 1].kind == "OP"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "WORD"
        ):
            idx += 2
            continue
        out.append(tokens[idx])
        idx += 1
    return tuple(out)


def _is_exact_qualified_col(
    tokens: Sequence[_SqlToken],
    *,
    allowed_qualifier: str,
    col_name: str,
) -> bool:
    if len(tokens) == 1:
        return tokens[0].kind == "WORD" and tokens[0].value == col_name
    if len(tokens) == 3:  # noqa: PLR2004
        return (
            tokens[0].kind == "WORD"
            and tokens[0].value == allowed_qualifier
            and tokens[1].kind == "OP"
            and tokens[1].value == "."
            and tokens[2].kind == "WORD"
            and tokens[2].value == col_name
        )
    return False


def _is_zero_arg_func_call(tokens: Sequence[_SqlToken], func_name: str) -> bool:
    return (
        len(tokens) == 3  # noqa: PLR2004
        and tokens[0].kind == "WORD"
        and tokens[0].value == func_name
        and tokens[1].kind == "LPAREN"
        and tokens[2].kind == "RPAREN"
    )


def _atom_is_exact_col_eq_func(
    raw_tokens: Sequence[_SqlToken],
    *,
    allowed_qualifier: str,
    col_name: str,
    func_name: str,
) -> bool:
    """Verify exact `[<table_name>.]<col_name> = [public.]<func_name>()` (or reversed)."""
    tokens = _strip_public_prefix(raw_tokens)
    eq_positions = [i for i, t in enumerate(tokens) if t.kind == "OP" and t.value == "="]
    if len(eq_positions) != 1:
        return False
    eq_idx = eq_positions[0]
    lhs = tokens[:eq_idx]
    rhs = tokens[eq_idx + 1 :]
    return (
        _is_exact_qualified_col(lhs, allowed_qualifier=allowed_qualifier, col_name=col_name)
        and _is_zero_arg_func_call(rhs, func_name)
    ) or (
        _is_zero_arg_func_call(lhs, func_name)
        and _is_exact_qualified_col(rhs, allowed_qualifier=allowed_qualifier, col_name=col_name)
    )


def _atom_is_tautology(raw_tokens: Sequence[_SqlToken]) -> bool:
    tokens = tuple(raw_tokens)
    if len(tokens) == 1 and tokens[0].kind == "WORD" and tokens[0].value == "true":
        return True
    return (
        len(tokens) == 3  # noqa: PLR2004
        and tokens[1].kind == "OP"
        and tokens[1].value == "="
        and tokens[0].kind in ("NUMBER", "STRING")
        and tokens[0] == tokens[2]
    )


def _atom_is_literal_false(raw_tokens: Sequence[_SqlToken]) -> bool:
    return len(raw_tokens) == 1 and raw_tokens[0].kind == "WORD" and raw_tokens[0].value == "false"


def _atom_has_forbidden_func(raw_tokens: Sequence[_SqlToken]) -> bool:
    return any(t.kind == "WORD" and t.value in _FORBIDDEN_GUARD_FUNCS for t in raw_tokens)


def _atom_is_ws_func_is_not_null(raw_tokens: Sequence[_SqlToken]) -> bool:
    tokens = _strip_public_prefix(raw_tokens)
    return (
        len(tokens) == 6  # noqa: PLR2004
        and _is_zero_arg_func_call(tokens[:3], "app_current_workspace_id")
        and tokens[3] == _SqlToken("WORD", "is")
        and tokens[4] == _SqlToken("WORD", "not")
        and tokens[5] == _SqlToken("WORD", "null")
    )


def _atom_is_col_is_null(
    raw_tokens: Sequence[_SqlToken],
    *,
    allowed_qualifier: str,
    col_name: str,
) -> bool:
    tokens = _strip_public_prefix(raw_tokens)
    if len(tokens) < 3:  # noqa: PLR2004
        return False
    return (
        _is_exact_qualified_col(tokens[:-2], allowed_qualifier=allowed_qualifier, col_name=col_name)
        and tokens[-2] == _SqlToken("WORD", "is")
        and tokens[-1] == _SqlToken("WORD", "null")
    )


def _strip_trailing_text_cast(tokens: Sequence[_SqlToken]) -> tuple[_SqlToken, ...]:
    if (
        len(tokens) >= 2  # noqa: PLR2004
        and tokens[-2] == _SqlToken("OP", "::")
        and tokens[-1].kind == "WORD"
        and tokens[-1].value in ("text", "varchar", "uuid")
    ):
        return tuple(tokens[:-2])
    return tuple(tokens)


def _atom_is_col_eq_string(
    raw_tokens: Sequence[_SqlToken],
    *,
    allowed_qualifier: str,
    col_name: str,
    expected_literal: str,
) -> bool:
    tokens = _strip_public_prefix(raw_tokens)
    eq_positions = [i for i, t in enumerate(tokens) if t.kind == "OP" and t.value == "="]
    if len(eq_positions) != 1:
        return False
    eq_idx = eq_positions[0]
    lhs = tokens[:eq_idx]
    rhs = _strip_trailing_text_cast(tokens[eq_idx + 1 :])
    return (
        _is_exact_qualified_col(lhs, allowed_qualifier=allowed_qualifier, col_name=col_name)
        and len(rhs) == 1
        and rhs[0] == _SqlToken("STRING", expected_literal)
    )


def _find_top_level_comma(tokens: Sequence[_SqlToken]) -> int:
    depth = 0
    for idx, tok in enumerate(tokens):
        if tok.kind in ("LPAREN", "OP") and tok.value in ("(", "["):
            depth += 1
        elif tok.kind in ("RPAREN", "OP") and tok.value in (")", "]"):
            depth -= 1
        elif depth == 0 and tok == _SqlToken("OP", ","):
            return idx
    return -1


def _parse_sql_role_array_literals(arr_part: Sequence[_SqlToken]) -> tuple[str, ...] | None:
    if (
        len(arr_part) < 4  # noqa: PLR2004
        or arr_part[0] != _SqlToken("WORD", "array")
        or arr_part[1] != _SqlToken("OP", "[")
        or arr_part[-1] != _SqlToken("OP", "]")
    ):
        return None
    segments: list[list[_SqlToken]] = [[]]
    for tok in arr_part[2:-1]:
        if tok == _SqlToken("OP", ","):
            segments.append([])
        else:
            segments[-1].append(tok)
    roles_seen: list[str] = []
    for seg in segments:
        cleaned = _strip_trailing_text_cast(seg)
        if not seg or len(cleaned) != 1 or cleaned[0].kind != "STRING":
            return None
        roles_seen.append(cleaned[0].value.strip().upper())
    return tuple(roles_seen)


def _atom_is_privileged_null_ws_role_guard(raw_tokens: Sequence[_SqlToken]) -> bool:
    """Verify `app_principal_has_role(NULL[::uuid], ARRAY['SERVER_ADMIN'[, 'WORKSPACE_ADMIN']])`."""
    if _atom_has_forbidden_func(raw_tokens):
        return False
    tokens = _strip_public_prefix(raw_tokens)
    is_role_call = (
        len(tokens) >= 7  # noqa: PLR2004
        and tokens[0] == _SqlToken("WORD", "app_principal_has_role")
        and tokens[1] == _SqlToken("LPAREN", "(")
        and tokens[-1] == _SqlToken("RPAREN", ")")
    )
    if not is_role_call:
        return False
    inner = tokens[2:-1]
    comma_idx = _find_top_level_comma(inner)
    if comma_idx <= 0:
        return False
    first_arg = _strip_trailing_text_cast(inner[:comma_idx])
    if first_arg != (_SqlToken("WORD", "null"),):
        return False
    roles_seen = _parse_sql_role_array_literals(inner[comma_idx + 1 :])
    return (
        roles_seen is not None
        and bool(roles_seen)
        and all(r in _PRIVILEGED_NULL_WS_ROLES for r in roles_seen)
    )


def _atom_is_local_admin_principal_guard(
    raw_tokens: Sequence[_SqlToken],
    *,
    table_name: str,
) -> bool:
    """Verify `principal_id = ANY (app_effective_principal_set())`."""
    tokens = _strip_public_prefix(raw_tokens)
    eq_positions = [i for i, t in enumerate(tokens) if t.kind == "OP" and t.value == "="]
    if len(eq_positions) != 1:
        return False
    eq_idx = eq_positions[0]
    lhs = tokens[:eq_idx]
    rhs = tokens[eq_idx + 1 :]
    if not _is_exact_qualified_col(lhs, allowed_qualifier=table_name, col_name="principal_id"):
        return False
    return (
        len(rhs) == 6  # noqa: PLR2004
        and rhs[0] == _SqlToken("WORD", "any")
        and rhs[1] == _SqlToken("LPAREN", "(")
        and _is_zero_arg_func_call(rhs[2:5], "app_effective_principal_set")
        and rhs[5] == _SqlToken("RPAREN", ")")
    )


def _atom_is_col_eq_col(
    raw_tokens: Sequence[_SqlToken],
    *,
    left_qual: str,
    left_col: str,
    right_qual: str,
    right_col: str,
) -> bool:
    tokens = _strip_public_prefix(raw_tokens)
    eq_positions = [i for i, t in enumerate(tokens) if t.kind == "OP" and t.value == "="]
    if len(eq_positions) != 1:
        return False
    eq_idx = eq_positions[0]
    lhs = tokens[:eq_idx]
    rhs = tokens[eq_idx + 1 :]
    return (
        _is_exact_qualified_col(lhs, allowed_qualifier=left_qual, col_name=left_col)
        and _is_exact_qualified_col(rhs, allowed_qualifier=right_qual, col_name=right_col)
    ) or (
        _is_exact_qualified_col(lhs, allowed_qualifier=right_qual, col_name=right_col)
        and _is_exact_qualified_col(rhs, allowed_qualifier=left_qual, col_name=left_col)
    )


_FORBIDDEN_SUBQUERY_CLAUSES: Final[frozenset[str]] = frozenset(
    {
        "union",
        "intersect",
        "except",
        "limit",
        "offset",
        "fetch",
        "group",
        "having",
        "window",
        "order",
    }
)


def _tokens_have_forbidden_subquery_clause(tokens: Sequence[_SqlToken]) -> bool:
    return any(tok.kind == "WORD" and tok.value in _FORBIDDEN_SUBQUERY_CLAUSES for tok in tokens)


def _comment_reactions_where_holds(node: _BoolNode) -> tuple[bool, bool]:
    """Return `(has_join_eq, has_ws_eq)` structurally across `EXISTS (... WHERE ...)` AST."""
    if isinstance(node, (_BoolNot, _BoolRejected)):
        return False, False
    if isinstance(node, _BoolAtom):
        if _atom_has_forbidden_func(node.tokens) or any(
            t.kind == "WORD" and t.value in _FORBIDDEN_SUBQUERY_CLAUSES for t in node.tokens
        ):
            return False, False
        is_join = _atom_is_col_eq_col(
            node.tokens,
            left_qual="ic",
            left_col="id",
            right_qual="comment_reactions",
            right_col="comment_id",
        )
        is_ws = _atom_is_exact_col_eq_func(
            node.tokens,
            allowed_qualifier="ic",
            col_name="workspace_id",
            func_name="app_current_workspace_id",
        )
        return is_join, is_ws
    if isinstance(node, _BoolAnd):
        join_ok = False
        ws_ok = False
        for item in node.items:
            j_sub, w_sub = _comment_reactions_where_holds(item)
            join_ok = join_ok or j_sub
            ws_ok = ws_ok or w_sub
        return join_ok, ws_ok
    # _BoolOr: every disjunct must establish BOTH join equality and workspace guard
    results = [_comment_reactions_where_holds(item) for item in node.items]
    return all(j for j, _ in results), all(w for _, w in results)


_MIN_EXISTS_TAIL_TOKENS: Final[int] = 5


def _extract_issue_comments_where_tokens(inner: Sequence[_SqlToken]) -> Sequence[_SqlToken]:
    if len(inner) < 7 or inner[0] != _SqlToken("WORD", "select"):  # noqa: PLR2004
        return ()
    tail = inner[2:]
    if (
        len(tail) < _MIN_EXISTS_TAIL_TOKENS
        or tail[0] != _SqlToken("WORD", "from")
        or tail[1] != _SqlToken("WORD", "issue_comments")
    ):
        return ()
    alias_offset = 3 if tail[2] == _SqlToken("WORD", "as") else 2
    if (
        len(tail) <= alias_offset + 1
        or tail[alias_offset] != _SqlToken("WORD", "ic")
        or tail[alias_offset + 1] != _SqlToken("WORD", "where")
    ):
        return ()
    where_tokens = tail[alias_offset + 2 :]
    if _tokens_have_forbidden_subquery_clause(where_tokens):
        return ()
    return where_tokens


def _atom_is_comment_reactions_guard(raw_tokens: Sequence[_SqlToken]) -> bool:
    """Verify `EXISTS (SELECT 1 FROM issue_comments ic WHERE ic.id = ... AND ...)`."""
    tokens = _strip_public_prefix(raw_tokens)
    is_exists = (
        len(tokens) >= 10  # noqa: PLR2004
        and tokens[0] == _SqlToken("WORD", "exists")
        and tokens[1] == _SqlToken("LPAREN", "(")
        and tokens[-1] == _SqlToken("RPAREN", ")")
    )
    if not is_exists:
        return False
    where_tokens = _extract_issue_comments_where_tokens(tokens[2:-1])
    if not where_tokens:
        return False
    try:
        where_ast = _SqlBoolParser(where_tokens).parse()
    except _SqlPredicateParseError:
        return False
    join_ok, ws_ok = _comment_reactions_where_holds(where_ast)
    return join_ok and ws_ok


def _table_has_any_write_privs(table: _TableSnapshotProto) -> bool:
    relay_privs: tuple[str, ...] = getattr(table, "kanban_relay_privileges", ())
    all_privs = (
        set(table.kanban_app_privileges) | set(table.app_rls_reader_privileges) | set(relay_privs)
    )
    return bool(all_privs & _WRITE_PRIVILEGES)


def _eval_special_table_workspace_atom(
    table_name: str,
    tokens: Sequence[_SqlToken],
) -> bool | None:
    if table_name == "workspaces":
        return _atom_is_exact_col_eq_func(
            tokens,
            allowed_qualifier="workspaces",
            col_name="id",
            func_name="app_current_workspace_id",
        )
    if table_name == "comment_reactions":
        return _atom_is_comment_reactions_guard(tokens)
    if table_name == "local_admin_credentials":
        return _atom_is_local_admin_principal_guard(tokens, table_name=table_name)
    return None


def _eval_atom_workspace_guard(
    table: _TableSnapshotProto,
    atom: _BoolAtom,
    *,
    is_with_check: bool,
    ws_nonnull: bool,
    priv_role_held: bool = False,
) -> bool:
    tokens = atom.tokens
    if not tokens or _atom_is_tautology(tokens) or _atom_has_forbidden_func(tokens):
        return False
    if is_with_check and _atom_is_literal_false(tokens):
        return True

    special = _eval_special_table_workspace_atom(table.table_name, tokens)
    if special is not None:
        return special

    if not table.has_workspace_id:
        return (not _table_has_any_write_privs(table)) and _atom_is_ws_func_is_not_null(tokens)

    tname = table.table_name
    if _atom_is_exact_col_eq_func(
        tokens,
        allowed_qualifier=tname,
        col_name="workspace_id",
        func_name="app_current_workspace_id",
    ):
        return True

    return (
        table.workspace_id_nullable
        and _atom_is_col_is_null(tokens, allowed_qualifier=tname, col_name="workspace_id")
        and (priv_role_held or (not is_with_check and tname == "oauth_clients" and ws_nonnull))
    )


def _nullable_conjunction_ast_holds(
    table: _TableSnapshotProto,
    conjuncts: Sequence[_BoolNode],
    *,
    is_with_check: bool,
    ws_nonnull: bool,
    priv_role_held: bool,
) -> bool:
    tname = table.table_name
    atoms = [c for c in conjuncts if isinstance(c, _BoolAtom)]
    if any(isinstance(c, _BoolRejected) for c in conjuncts):
        return False
    has_ws_null = any(
        _atom_is_col_is_null(a.tokens, allowed_qualifier=tname, col_name="workspace_id")
        for a in atoms
    )
    has_sys_tag = any(
        _atom_is_col_eq_string(
            a.tokens,
            allowed_qualifier=tname,
            col_name="scope_kind",
            expected_literal="system",
        )
        or _atom_is_col_eq_string(
            a.tokens,
            allowed_qualifier=tname,
            col_name="scope_tier",
            expected_literal="global",
        )
        for a in atoms
    )
    if not (has_ws_null or has_sys_tag):
        return False
    if is_with_check:
        return priv_role_held
    return priv_role_held or (
        ws_nonnull and has_ws_null and has_sys_tag and tname == "default_workflow_hooks"
    )


def _eval_bool_ast(
    table: _TableSnapshotProto,
    node: _BoolNode,
    *,
    is_with_check: bool,
    ws_nonnull: bool = False,
    priv_role_held: bool = False,
) -> bool:
    if isinstance(node, (_BoolNot, _BoolRejected)):
        return False
    if isinstance(node, _BoolAtom):
        return _eval_atom_workspace_guard(
            table,
            node,
            is_with_check=is_with_check,
            ws_nonnull=ws_nonnull,
            priv_role_held=priv_role_held,
        )
    if isinstance(node, _BoolOr):
        return all(
            _eval_bool_ast(
                table,
                branch,
                is_with_check=is_with_check,
                ws_nonnull=ws_nonnull,
                priv_role_held=priv_role_held,
            )
            for branch in node.items
        )
    # _BoolAnd: distribute established `ws_nonnull` and `priv_role_held` facts to sibling conjuncts
    if any(isinstance(c, _BoolAtom) and _atom_is_tautology(c.tokens) for c in node.items):
        return False
    eff_ws_nonnull = ws_nonnull or any(
        isinstance(c, _BoolAtom) and _atom_is_ws_func_is_not_null(c.tokens) for c in node.items
    )
    eff_priv_role = priv_role_held or any(
        isinstance(c, _BoolAtom) and _atom_is_privileged_null_ws_role_guard(c.tokens)
        for c in node.items
    )
    if table.workspace_id_nullable and _nullable_conjunction_ast_holds(
        table,
        node.items,
        is_with_check=is_with_check,
        ws_nonnull=eff_ws_nonnull,
        priv_role_held=eff_priv_role,
    ):
        return True
    return any(
        _eval_bool_ast(
            table,
            conj,
            is_with_check=is_with_check,
            ws_nonnull=eff_ws_nonnull,
            priv_role_held=eff_priv_role,
        )
        for conj in node.items
    )


def _is_recognized_workspace_predicate(
    table: _TableSnapshotProto,
    expr: str | None,
    *,
    is_with_check: bool,
) -> bool:
    """Return True iff SQL policy expression enforces a recognized tenant/principal guard."""
    if expr is None or not expr.strip():
        return False
    try:
        tokens = _tokenize_sql_bool(expr)
        if not tokens:
            return False
        ast_root = _SqlBoolParser(tokens).parse()
    except _SqlPredicateParseError:
        return False
    return _eval_bool_ast(table, ast_root, is_with_check=is_with_check)


def _is_tautological_sql_expr(expr: str | None) -> bool:
    if expr is None or not expr.strip():
        return True
    try:
        tokens = _tokenize_sql_bool(expr)
        ast_root = _SqlBoolParser(tokens).parse()
    except _SqlPredicateParseError:
        return False
    return isinstance(ast_root, _BoolAtom) and _atom_is_tautology(ast_root.tokens)


def _policy_applies_to_cmd(policy: _PolicyEntryProto, cmd: str) -> bool:
    return policy.cmd in ("ALL", cmd)


def _has_valid_restrictive_guard(
    table: _TableSnapshotProto,
    restrictive_policies: Sequence[_PolicyEntryProto],
    *,
    privilege_source: _TableSnapshotProto | None = None,
) -> bool:
    eff_source = privilege_source or table
    needs_app = bool(table.kanban_app_privileges or eff_source.kanban_app_privileges)
    needs_reader = bool(table.app_rls_reader_privileges or eff_source.app_rls_reader_privileges)
    table_relay: tuple[str, ...] = getattr(table, "kanban_relay_privileges", ())
    src_relay: tuple[str, ...] = getattr(eff_source, "kanban_relay_privileges", ())
    needs_relay = bool(table_relay or src_relay)
    for pol in restrictive_policies:
        if pol.cmd != "ALL":
            continue
        pol_roles = set(pol.roles)
        covers_app = (not needs_app) or bool(pol_roles & {"public", "kanban_app"})
        covers_rdr = (not needs_reader) or bool(pol_roles & {"public", "app_rls_reader"})
        covers_rel = (not needs_relay) or bool(pol_roles & {"public", "kanban_relay"})
        if not (covers_app and covers_rdr and covers_rel):
            continue
        qual_ok = _is_recognized_workspace_predicate(table, pol.qual, is_with_check=False)
        eff_wc = pol.with_check if pol.with_check is not None else pol.qual
        wc_ok = _is_recognized_workspace_predicate(table, eff_wc, is_with_check=True)
        if qual_ok and wc_ok:
            return True
    return False


def _ancestor_has_restrictive_guard(
    table: _TableSnapshotProto,
    tables_by_name: Mapping[str, _TableSnapshotProto],
) -> bool:
    """Walk parent/grandparent partition hierarchy verifying ancestor restrictive RLS guard."""
    visited: set[str] = {table.table_name}
    cur_parent_name = table.parent_table
    steps = 0
    while cur_parent_name and steps < _MAX_PARTITION_ANCESTOR_DEPTH:
        if cur_parent_name in visited:
            return False
        visited.add(cur_parent_name)
        steps += 1
        anc = tables_by_name.get(cur_parent_name)
        if anc is None:
            return False
        if not anc.row_security_enabled or not anc.force_row_security:
            return False
        anc_app_pols = [p for p in anc.policies if set(p.roles) & _APP_TARGET_ROLES]
        anc_rest = [p for p in anc_app_pols if not p.permissive]
        if _has_valid_restrictive_guard(anc, anc_rest, privilege_source=table):
            return True
        if anc.is_partition and not anc_app_pols and anc.parent_table:
            cur_parent_name = anc.parent_table
            continue
        return False
    return False


def _audit_update_symmetry(
    table: _TableSnapshotProto,
    app_policies: list[_PolicyEntryProto],
    *,
    has_restrictive: bool,
) -> tuple[bool, RlsVerdict, list[str]]:
    relay_privs: tuple[str, ...] = getattr(table, "kanban_relay_privileges", ())
    has_update_priv = (
        "UPDATE" in table.kanban_app_privileges
        or "UPDATE" in table.app_rls_reader_privileges
        or "UPDATE" in relay_privs
    )
    if not has_update_priv:
        return True, RlsVerdict.PROVEN, []
    symmetric = True
    verdict = RlsVerdict.PROVEN
    reasons: list[str] = []
    for pol in app_policies:
        if pol.cmd not in ("UPDATE", "ALL"):
            continue
        eff_wc = pol.with_check if pol.with_check is not None else pol.qual
        qual_has_ws = _is_recognized_workspace_predicate(table, pol.qual, is_with_check=False)
        wc_has_ws = _is_recognized_workspace_predicate(table, eff_wc, is_with_check=True)
        tautological_wc = _is_tautological_sql_expr(eff_wc)
        if (
            tautological_wc
            or (qual_has_ws and not wc_has_ws)
            or (not has_restrictive and not wc_has_ws)
        ):
            symmetric = False
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            reasons.append(f"asymmetric or unguarded UPDATE WITH CHECK on policy {pol.policy_name}")
    return symmetric, verdict, reasons


def _split_top_level_arg_tokens(
    tokens: Sequence[_SqlToken],
) -> tuple[tuple[_SqlToken, ...], ...]:
    """Split a function call's inner token sequence on top-level commas."""
    args: list[tuple[_SqlToken, ...]] = []
    depth = 0
    start = 0
    for idx, tok in enumerate(tokens):
        if tok.kind == "LPAREN":
            depth += 1
        elif tok.kind == "RPAREN":
            depth -= 1
        elif tok.kind == "OP" and tok.value == "," and depth == 0:
            args.append(tuple(tokens[start:idx]))
            start = idx + 1
    args.append(tuple(tokens[start:]))
    return tuple(args)


def _atom_is_positive_capability_call(
    tokens: Sequence[_SqlToken],
    allowed_funcs: frozenset[str],
) -> bool:
    """Return True iff the entire atom is a positive call to an allowed capability helper."""
    norm = _strip_public_prefix(tokens)
    if len(norm) < 3 or norm[0].kind != "WORD" or norm[0].value not in allowed_funcs:  # noqa: PLR2004
        return False
    if norm[1].kind != "LPAREN":
        return False
    try:
        close_idx = _find_matching_rparen(norm, 1)
    except _SqlPredicateParseError:
        return False
    tail = norm[close_idx + 1 :]
    if not tail:
        return True
    return (
        len(tail) == 2  # noqa: PLR2004
        and (
            (tail[0].kind == "OP" and tail[0].value == "=")
            or (tail[0].kind == "WORD" and tail[0].value == "is")
        )
        and tail[1].kind == "WORD"
        and tail[1].value == "true"
    )


def _node_enforces_capability_helper(
    node: _BoolNode,
    allowed_funcs: frozenset[str],
) -> bool:
    """Verify AST-level positive enforcement of a capability helper across all OR branches."""
    if isinstance(node, _BoolAnd):
        return any(_node_enforces_capability_helper(item, allowed_funcs) for item in node.items)
    if isinstance(node, _BoolOr):
        return bool(node.items) and all(
            _node_enforces_capability_helper(item, allowed_funcs) for item in node.items
        )
    if isinstance(node, _BoolAtom):
        return _atom_is_positive_capability_call(node.tokens, allowed_funcs)
    return False


def _policy_expr_calls_capability_helper(table_name: str, expr: str | None) -> bool:
    if expr is None or not expr.strip():
        return False
    try:
        ast_root = _SqlBoolParser(_tokenize_sql_bool(expr)).parse()
    except _SqlPredicateParseError:
        return False
    allowed_funcs = (
        frozenset({"app_has_object_capability", "app_attachment_owner_has_capability"})
        if table_name == "attachments"
        else frozenset({"app_has_object_capability"})
    )
    return _node_enforces_capability_helper(ast_root, allowed_funcs)


def _collect_capability_calls_from_ast(
    node: _BoolNode,
    allowed_funcs: frozenset[str],
    out: list[tuple[str, tuple[tuple[_SqlToken, ...], ...]]],
) -> None:
    """Recursively collect every capability helper invocation from parsed AST atoms."""
    if isinstance(node, (_BoolAnd, _BoolOr)):
        for item in node.items:
            _collect_capability_calls_from_ast(item, allowed_funcs, out)
        return
    if isinstance(node, _BoolNot):
        _collect_capability_calls_from_ast(node.operand, allowed_funcs, out)
        return
    if not isinstance(node, _BoolAtom):
        return
    norm = _strip_public_prefix(node.tokens)
    idx = 0
    limit = len(norm)
    while idx < limit:
        if (
            norm[idx].kind == "WORD"
            and norm[idx].value in allowed_funcs
            and idx + 1 < limit
            and norm[idx + 1].kind == "LPAREN"
        ):
            close_idx = _find_matching_rparen(norm, idx + 1)
            arg_slices = _split_top_level_arg_tokens(norm[idx + 2 : close_idx])
            out.append((norm[idx].value, arg_slices))
            idx = close_idx + 1
            continue
        idx += 1


def _extract_strict_attachment_mask(
    func_name: str,
    arg_slices: tuple[tuple[_SqlToken, ...], ...],
) -> tuple[int | None, str | None]:
    """Extract a plain positive integer capability mask literal; reject casts/expressions."""
    if func_name == "app_attachment_owner_has_capability":
        if len(arg_slices) not in (4, 5):
            return None, f"unexpected arg count {len(arg_slices)} for {func_name}"
        mask_tokens = arg_slices[3]
    else:
        if len(arg_slices) != 2:  # noqa: PLR2004
            return None, f"unexpected arg count {len(arg_slices)} for {func_name}"
        mask_tokens = arg_slices[1]
    if len(mask_tokens) != 1 or mask_tokens[0].kind != "NUMBER":
        rendered = " ".join(t.value for t in mask_tokens) or "<empty>"
        return None, f"non-literal or cast/expression capability mask ({rendered})"
    return int(mask_tokens[0].value), None


def _audit_attachments_view_bit_symmetry(
    permissive_policies: Sequence[_PolicyEntryProto],
) -> tuple[bool, RlsVerdict, list[str]]:
    """Enforce AST-level p6_62 VIEW-bit symmetry & command-to-mask binding on `attachments`."""
    att_funcs = frozenset({"app_has_object_capability", "app_attachment_owner_has_capability"})
    widened = False
    verdict = RlsVerdict.PROVEN
    reasons: list[str] = []
    for pol in permissive_policies:
        for label, expr in (("USING", pol.qual), ("WITH CHECK", pol.with_check)):
            if not expr:
                continue
            try:
                ast_root = _SqlBoolParser(_tokenize_sql_bool(expr)).parse()
            except _SqlPredicateParseError as exc:
                widened = True
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
                reasons.append(
                    f"attachments policy {pol.policy_name} ({label}) failed AST parse: {exc}"
                )
                continue

            if not _node_enforces_capability_helper(ast_root, att_funcs):
                widened = True
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
                reasons.append(
                    f"attachments policy {pol.policy_name} ({label}) does not positively enforce "
                    "a capability helper across all branches"
                )

            calls: list[tuple[str, tuple[tuple[_SqlToken, ...], ...]]] = []
            _collect_capability_calls_from_ast(ast_root, att_funcs, calls)
            allowed_for_cmd = _ATTACHMENT_CAPABILITY_MASKS_BY_CMD.get(
                (pol.cmd, label), _ALLOWED_ATTACHMENT_CAPABILITY_MASKS
            )
            for func_name, arg_slices in calls:
                mask_val, err_msg = _extract_strict_attachment_mask(func_name, arg_slices)
                if err_msg is not None or mask_val is None:
                    widened = True
                    verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
                    reasons.append(
                        f"attachments policy {pol.policy_name} ({label}) rejected: {err_msg}"
                    )
                    continue
                if mask_val not in allowed_for_cmd:
                    widened = True
                    verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
                    reasons.append(
                        f"attachments policy {pol.policy_name} ({pol.cmd} {label}) uses "
                        f"capability mask {mask_val} lacking VIEW-bit symmetry "
                        f"(expected {sorted(allowed_for_cmd)})"
                    )
    return widened, verdict, reasons


def _audit_capability_gated_select_policies(
    table: _TableSnapshotProto,
    permissive_policies: list[_PolicyEntryProto],
) -> tuple[bool, RlsVerdict, list[str]]:
    if table.table_name not in _CAPABILITY_GATED_OBJECT_TABLES:
        return False, RlsVerdict.PROVEN, []
    widened = False
    verdict = RlsVerdict.PROVEN
    reasons: list[str] = []
    for pol in permissive_policies:
        if pol.cmd not in ("SELECT", "ALL"):
            continue
        if not _policy_expr_calls_capability_helper(table.table_name, pol.qual):
            widened = True
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            reasons.append(
                f"capability-gated object table {table.table_name} has PERMISSIVE SELECT policy "
                f"{pol.policy_name} bypassing capability check"
            )
    if table.table_name == "attachments":
        att_widened, att_verdict, att_reasons = _audit_attachments_view_bit_symmetry(
            permissive_policies
        )
        widened = widened or att_widened
        verdict = _worst_verdict(verdict, att_verdict)
        reasons.extend(att_reasons)
    return widened, verdict, reasons


def _audit_unrestricted_permissive_policies(
    table: _TableSnapshotProto,
    app_policies: list[_PolicyEntryProto],
    permissive_policies: list[_PolicyEntryProto],
    initial_verdict: RlsVerdict,
) -> tuple[bool, RlsVerdict, list[str]]:
    permissive_or_widening = False
    verdict = initial_verdict
    reasons: list[str] = []
    for cmd in _CRUD_COMMANDS:
        cmd_perms = [p for p in permissive_policies if _policy_applies_to_cmd(p, cmd)]
        if len(cmd_perms) >= 2:  # noqa: PLR2004
            permissive_or_widening = True
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            reasons.append(
                f"multiple PERMISSIVE policies for {cmd} without AS RESTRICTIVE workspace guard"
            )
        for pol in cmd_perms:
            expr_to_check = pol.with_check if cmd == "INSERT" else pol.qual
            if _is_tautological_sql_expr(expr_to_check):
                permissive_or_widening = True
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
                reasons.append(
                    f"unguarded PERMISSIVE policy {pol.policy_name} ({cmd}) without "
                    "AS RESTRICTIVE workspace guard"
                )
            elif not _is_recognized_workspace_predicate(
                table, expr_to_check, is_with_check=(cmd == "INSERT")
            ):
                verdict = _worst_verdict(verdict, RlsVerdict.UNKNOWN)
                reasons.append(f"unrecognized predicate on policy {pol.policy_name} ({cmd})")

    if verdict == RlsVerdict.PROVEN:
        relay_privs: tuple[str, ...] = getattr(table, "kanban_relay_privileges", ())
        has_privs = bool(
            table.kanban_app_privileges or table.app_rls_reader_privileges or relay_privs
        )
        if not app_policies and has_privs:
            verdict = _worst_verdict(verdict, RlsVerdict.UNKNOWN)
            reasons.append("app privileges granted with zero RLS policies")
        else:
            verdict = _worst_verdict(verdict, RlsVerdict.POSSIBLE)
            reasons.append("missing AS RESTRICTIVE workspace guard")
    return permissive_or_widening, verdict, reasons


def _evaluate_single_table(
    table: _TableSnapshotProto,
    effective_policies: Sequence[_PolicyEntryProto],
    *,
    parent_has_restrictive: bool = False,
) -> RlsTableProof:
    reasons: list[str] = []
    verdict = RlsVerdict.PROVEN
    permissive_or_widening = False

    if not table.row_security_enabled or not table.force_row_security:
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        reasons.append("missing ENABLE or FORCE ROW LEVEL SECURITY")

    reader_writes = sorted(set(table.app_rls_reader_privileges) & _WRITE_PRIVILEGES)
    if reader_writes:
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        reasons.append(
            f"read-only role app_rls_reader holds forbidden write privilege(s): {reader_writes}"
        )

    relay_privs: tuple[str, ...] = getattr(table, "kanban_relay_privileges", ())
    ag_rt_privs: tuple[str, ...] = getattr(table, "kanban_agent_runtime_privileges", ())
    if ag_rt_privs:
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        reasons.append(
            "secret-unwrap role kanban_agent_runtime holds forbidden table privilege(s): "
            f"{list(ag_rt_privs)}"
        )
    app_policies = [p for p in effective_policies if set(p.roles) & _APP_TARGET_ROLES]
    restrictive_policies = [p for p in app_policies if not p.permissive]
    permissive_policies = [p for p in app_policies if p.permissive]
    has_restrictive = _has_valid_restrictive_guard(table, restrictive_policies)

    # PostgreSQL leaf partitions do not inherit parent RLS policies on direct SELECT;
    # 0 direct policies + ENABLE/FORCE RLS enforces kernel default-deny on direct partition queries.
    if table.is_partition and not app_policies and parent_has_restrictive and not reader_writes:
        return RlsTableProof(
            table_name=table.table_name,
            verdict=verdict,
            is_partition=True,
            parent_table=table.parent_table,
            is_isolated_owner_table=False,
            row_security_enabled=table.row_security_enabled,
            force_row_security=table.force_row_security,
            has_restrictive_workspace_guard=True,
            permissive_or_widening_detected=False,
            update_using_with_check_symmetric=True,
            unbound_workspace_leak_detected=False,
            reasons=tuple(reasons),
        )

    is_isolated_owner = (
        table.owner_role in _ISOLATED_OWNER_ROLES
        and not table.kanban_app_privileges
        and not table.app_rls_reader_privileges
        and not relay_privs
        and not ag_rt_privs
    )
    if is_isolated_owner:
        if permissive_policies and not has_restrictive:
            verdict = _worst_verdict(verdict, RlsVerdict.POSSIBLE)
            reasons.append("isolated owner table has app-targeted PERMISSIVE policy without guard")
        return RlsTableProof(
            table_name=table.table_name,
            verdict=verdict,
            is_partition=table.is_partition,
            parent_table=table.parent_table,
            is_isolated_owner_table=True,
            row_security_enabled=table.row_security_enabled,
            force_row_security=table.force_row_security,
            has_restrictive_workspace_guard=True,
            permissive_or_widening_detected=False,
            update_using_with_check_symmetric=True,
            unbound_workspace_leak_detected=False,
            reasons=tuple(reasons),
        )

    update_symmetric, upd_verdict, upd_reasons = _audit_update_symmetry(
        table, app_policies, has_restrictive=has_restrictive
    )
    verdict = _worst_verdict(verdict, upd_verdict)
    reasons.extend(upd_reasons)

    cap_widened, cap_verdict, cap_reasons = _audit_capability_gated_select_policies(
        table, permissive_policies
    )
    if cap_widened:
        permissive_or_widening = True
        verdict = _worst_verdict(verdict, cap_verdict)
        reasons.extend(cap_reasons)

    if not has_restrictive:
        unrest_widened, perm_verdict, perm_reasons = _audit_unrestricted_permissive_policies(
            table, app_policies, permissive_policies, verdict
        )
        permissive_or_widening = permissive_or_widening or unrest_widened
        verdict = _worst_verdict(verdict, perm_verdict)
        reasons.extend(perm_reasons)

    return RlsTableProof(
        table_name=table.table_name,
        verdict=verdict,
        is_partition=table.is_partition,
        parent_table=table.parent_table,
        is_isolated_owner_table=False,
        row_security_enabled=table.row_security_enabled,
        force_row_security=table.force_row_security,
        has_restrictive_workspace_guard=has_restrictive,
        permissive_or_widening_detected=permissive_or_widening,
        update_using_with_check_symmetric=update_symmetric,
        unbound_workspace_leak_detected=False,
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _audit_role_snapshots(snapshot: _CatalogSnapshotProto) -> tuple[RlsVerdict, list[str]]:
    verdict = RlsVerdict.PROVEN
    role_violations: list[str] = []
    roles_by_name = {r.role_name: r for r in snapshot.roles}
    for required_role in _ALL_REQUIRED_DB_ROLES:
        r_snap = roles_by_name.get(required_role)
        if r_snap is None:
            role_violations.append(f"missing required database role {required_role}")
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            continue

        can_create_db = bool(getattr(r_snap, "can_create_db", False))
        if required_role in _NON_BYPASS_DB_ROLES:
            if (
                r_snap.is_superuser
                or r_snap.can_bypass_rls
                or r_snap.can_create_role
                or can_create_db
            ):
                role_violations.append(
                    f"role {required_role} possesses forbidden superuser/bypassrls/"
                    "createrole/createdb flag"
                )
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            unexpected_memberships = sorted(
                set(r_snap.member_of) - _ALLOWED_ROLE_MEMBERSHIPS[required_role]
            )
            if unexpected_memberships:
                role_violations.append(
                    f"role {required_role} inherits unexpected memberships: "
                    f"{unexpected_memberships}"
                )
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        else:
            # kanban_migrator: must never hold SUPERUSER, CREATEDB, or host-filesystem roles
            if r_snap.is_superuser or can_create_db:
                role_violations.append(
                    f"role {required_role} possesses forbidden superuser/createdb flag"
                )
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            host_roles = sorted(set(r_snap.member_of) & _FORBIDDEN_MIGRATOR_MEMBERSHIPS)
            if host_roles:
                role_violations.append(
                    f"role {required_role} inherits forbidden host-access roles: {host_roles}"
                )
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    return verdict, role_violations


def _audit_secdef_secret_exposure(fn: _SecDefSnapshotProto, sig: str) -> list[str]:
    secret_cols: tuple[str, ...] = tuple(getattr(fn, "secret_return_columns", ()))
    if not secret_cols:
        return []
    has_guard = bool(getattr(fn, "prosrc_has_auth_guard", False))
    if has_guard:
        return []
    exec_roles = set(getattr(fn, "execute_roles", ()))
    if fn.public_can_execute:
        exec_roles.add("public")

    violations: list[str] = []
    ro_or_pub = sorted(exec_roles & {"public", "app_rls_reader", "kanban_relay"})
    if ro_or_pub:
        violations.append(
            f"{sig}: unguarded secret-returning RPC ({', '.join(secret_cols)}) "
            f"granted EXECUTE to {ro_or_pub}"
        )
    if "kanban_app" in exec_roles:
        allowlist_key = (fn.schema_name, fn.func_name, fn.identity_args.strip().lower())
        is_allowlisted_login_hash_rpc = allowlist_key in _ALLOWLISTED_LOGIN_HASH_RPCS and all(
            col.endswith("_hash") for col in secret_cols
        )
        if not is_allowlisted_login_hash_rpc:
            violations.append(
                f"{sig}: unguarded secret-returning RPC ({', '.join(secret_cols)}) "
                "granted EXECUTE to kanban_app"
            )
    return violations


def _audit_secdef_single_fn(
    fn: _SecDefSnapshotProto,
) -> tuple[RlsVerdict, list[str]]:
    verdict = RlsVerdict.PROVEN
    violations: list[str] = []
    sig = f"{fn.schema_name}.{fn.func_name}({fn.identity_args})"
    if not fn.pinned_search_path:
        violations.append(f"{sig}: missing safe pinned search_path")
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    if fn.public_can_execute:
        violations.append(f"{sig}: PUBLIC retains EXECUTE privilege")
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    secret_violations = _audit_secdef_secret_exposure(fn, sig)
    if secret_violations:
        violations.extend(secret_violations)
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    exec_roles = set(getattr(fn, "execute_roles", ()))
    if "kanban_agent_runtime" in exec_roles and (fn.schema_name, fn.func_name) != (
        "public",
        "ai_provider_secret",
    ):
        violations.append(
            f"{sig}: secret-unwrap role kanban_agent_runtime granted unexpected EXECUTE"
        )
        verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    if bool(getattr(fn, "is_trigger", False)):
        runtime_trg_roles = sorted(exec_roles & _APP_TARGET_ROLES)
        if runtime_trg_roles:
            violations.append(
                f"{sig}: SECURITY DEFINER trigger grants EXECUTE to runtime roles "
                f"{runtime_trg_roles}"
            )
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    return verdict, violations


def _audit_secdef_and_views(
    snapshot: _CatalogSnapshotProto,
) -> tuple[RlsVerdict, list[str], list[str]]:
    verdict = RlsVerdict.PROVEN
    secdef_violations: list[str] = []
    view_violations: list[str] = []
    for fn in snapshot.security_definer_functions:
        fn_verdict, fn_violations = _audit_secdef_single_fn(fn)
        secdef_violations.extend(fn_violations)
        verdict = _worst_verdict(verdict, fn_verdict)

    for vw in snapshot.views:
        if not vw.app_accessible:
            continue
        if vw.relkind == "m":
            view_violations.append(
                f"{vw.schema_name}.{vw.view_name}: exposed materialized view bypasses RLS"
            )
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        elif not vw.security_invoker:
            view_violations.append(
                f"{vw.schema_name}.{vw.view_name}: exposed view owned by {vw.owner_role} "
                "without security_invoker=true"
            )
            if vw.owner_bypasses_rls or vw.owner_role in _PRIVILEGED_VIEW_OWNERS:
                verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            else:
                verdict = _worst_verdict(verdict, RlsVerdict.POSSIBLE)
    return verdict, secdef_violations, view_violations


def evaluate_catalog_snapshot(snapshot: _CatalogSnapshotProto) -> RlsEquivalenceReport:
    """Evaluate a pure `RlsCatalogSnapshot` into a 4-verdict `RlsEquivalenceReport`."""
    role_verdict, role_violations = _audit_role_snapshots(snapshot)
    sv_verdict, secdef_violations, view_violations = _audit_secdef_and_views(snapshot)
    overall = _worst_verdict(role_verdict, sv_verdict)

    tables_by_name = {t.table_name: t for t in snapshot.tables}
    counts: dict[str, int] = {
        RlsVerdict.PROVEN.value: 0,
        RlsVerdict.LEAK.value: 0,
        RlsVerdict.POSSIBLE.value: 0,
        RlsVerdict.UNKNOWN.value: 0,
        "EXEMPT": 0,
    }
    proofs: list[RlsTableProof] = []
    for tbl in snapshot.tables:
        if tbl.is_exempt:
            counts["EXEMPT"] += 1
            continue
        parent_restrictive = (
            _ancestor_has_restrictive_guard(tbl, tables_by_name)
            if tbl.is_partition and tbl.parent_table
            else False
        )
        proof = _evaluate_single_table(
            tbl,
            tbl.policies,
            parent_has_restrictive=parent_restrictive,
        )
        proofs.append(proof)
        counts[proof.verdict.value] += 1
        overall = _worst_verdict(overall, proof.verdict)

    all_proven = (
        overall == RlsVerdict.PROVEN
        and counts[RlsVerdict.LEAK.value] == 0
        and counts[RlsVerdict.POSSIBLE.value] == 0
        and counts[RlsVerdict.UNKNOWN.value] == 0
        and not role_violations
        and not secdef_violations
        and not view_violations
    )
    return RlsEquivalenceReport(
        overall_verdict=overall,
        all_proven=all_proven,
        counts=counts,
        role_violations=tuple(role_violations),
        secdef_violations=tuple(secdef_violations),
        exposed_view_violations=tuple(view_violations),
        tables=tuple(proofs),
        equivalence_probes_executed=False,
        equivalence_probes=(),
    )


async def _seed_probe_fixture(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Seed ephemeral 2-workspace equivalence fixture inside an active SAVEPOINT."""
    tag = uuid.uuid4().hex[:10]
    ids = {
        "ws_a": uuid.uuid4(),
        "ws_b": uuid.uuid4(),
        "admin_a": uuid.uuid4(),
        "member_a": uuid.uuid4(),
        "denied_a": uuid.uuid4(),
        "guest_a": uuid.uuid4(),
        "agent_a": uuid.uuid4(),
        "member_b": uuid.uuid4(),
        "server_admin_b": uuid.uuid4(),
        "proj_a1": uuid.uuid4(),
        "proj_a2": uuid.uuid4(),
        "issue_a1": uuid.uuid4(),
        "issue_a2": uuid.uuid4(),
        "priv_view_a1": uuid.uuid4(),
        "att_a1": uuid.uuid4(),
    }

    for key, slug_suffix in (("ws_a", "a"), ("ws_b", "b")):
        await session.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
            {"id": ids[key], "slug": f"pgrls-{slug_suffix}-{tag}", "name": f"PGRLS {slug_suffix}"},
        )

    principals_spec = (
        ("admin_a", "ws_a", "USER", "Admin A"),
        ("member_a", "ws_a", "USER", "Member A"),
        ("denied_a", "ws_a", "USER", "Denied Member A"),
        ("guest_a", "ws_a", "USER", "Direct Share Guest A"),
        ("agent_a", "ws_a", "AGENT", "OBO Agent A"),
        ("member_b", "ws_b", "USER", "Member B"),
        ("server_admin_b", "ws_b", "USER", "Server Admin B"),
    )
    for p_key, ws_key, p_type, name in principals_spec:
        if p_type == "USER":
            await session.execute(
                text(
                    "SELECT register_object('user'::object_kind, :ws, NULL, :ck, :nm, :pid, :pid)"
                ),
                {
                    "ws": ids[ws_key],
                    "ck": f"usr-{p_key}-{tag}",
                    "nm": name,
                    "pid": ids[p_key],
                },
            )
        await session.execute(
            text(
                "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
                "VALUES (:id, :pt, :ws, :nm, 'ACTIVE')"
            ),
            {"id": ids[p_key], "pt": p_type, "ws": ids[ws_key], "nm": name},
        )
        if p_type == "USER":
            await session.execute(
                text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws, :em)"),
                {"id": ids[p_key], "ws": ids[ws_key], "em": f"{p_key}-{tag}@pgrls.local"},
            )

    for proj_key, iss_key, idx in (
        ("proj_a1", "issue_a1", 1),
        ("proj_a2", "issue_a2", 2),
    ):
        pkey = f"PA{idx}{tag[:3].upper()}"
        await session.execute(
            text("SELECT register_object('project'::object_kind, :ws, NULL, :ck, :nm, :adm, :id)"),
            {
                "ws": ids["ws_a"],
                "ck": pkey,
                "nm": f"Project {idx}",
                "adm": ids["admin_a"],
                "id": ids[proj_key],
            },
        )
        await session.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name) "
                "VALUES (:id, :ws, :ck, :nm)"
            ),
            {
                "id": ids[proj_key],
                "ws": ids["ws_a"],
                "ck": pkey,
                "nm": f"Project {idx}",
            },
        )
        st_id = (
            await session.execute(
                text(
                    "SELECT id FROM workflow_states "
                    "WHERE project_id = :pid AND is_default = true LIMIT 1"
                ),
                {"pid": ids[proj_key]},
            )
        ).scalar_one()
        prio_id = (
            await session.execute(
                text(
                    "SELECT id FROM project_priorities "
                    "WHERE project_id = :pid AND is_default = true LIMIT 1"
                ),
                {"pid": ids[proj_key]},
            )
        ).scalar_one()
        await session.execute(
            text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :pid"),
            {"pid": ids[proj_key]},
        )
        await session.execute(
            text("SELECT register_object('issue'::object_kind, :ws, :pid, :ck, :nm, :adm, :id)"),
            {
                "ws": ids["ws_a"],
                "pid": ids[proj_key],
                "ck": f"{pkey}-1",
                "nm": f"Issue {idx}",
                "adm": ids["admin_a"],
                "id": ids[iss_key],
            },
        )
        await session.execute(
            text(
                "INSERT INTO issues ("
                "  id, workspace_id, project_id, sequence_id, state_id, priority_id, "
                "  summary, created_by_id, board_rank"
                ") VALUES (:id, :ws, :pid, 1, :sid, :prid, :nm, :adm, '0|hzzzzz:')"
            ),
            {
                "id": ids[iss_key],
                "ws": ids["ws_a"],
                "pid": ids[proj_key],
                "sid": st_id,
                "prid": prio_id,
                "nm": f"Issue {idx}",
                "adm": ids["admin_a"],
            },
        )

    # Attachment owned by issue_a1 for attachments RLS equivalence probes
    att_hash = f"{tag}{'a' * 54}"[:64]
    storage_key = f"sha256/{att_hash[:2]}/{att_hash[2:4]}/{att_hash}"
    await session.execute(
        text(
            "INSERT INTO attachments ("
            "  id, workspace_id, project_id, issue_id, owner_object_id, owner_object_type, "
            "  uploaded_by_id, original_filename, content_type, byte_size, blob_sha256, "
            "  storage_key"
            ") VALUES ("
            "  :id, :ws, :pid, :iss, :iss, 'issue'::object_kind, "
            "  :adm, 'probe.png', 'image/png', 68, decode(:sha, 'hex'), :sk"
            ")"
        ),
        {
            "id": ids["att_a1"],
            "ws": ids["ws_a"],
            "pid": ids["proj_a1"],
            "iss": ids["issue_a1"],
            "adm": ids["admin_a"],
            "sha": att_hash,
            "sk": storage_key,
        },
    )

    # Project-scoped private saved view owned by admin_a
    await session.execute(
        text("SELECT register_object('view'::object_kind, :ws, :pid, :ck, :nm, :adm, :id)"),
        {
            "ws": ids["ws_a"],
            "pid": ids["proj_a1"],
            "ck": f"view-priv-{tag}",
            "nm": "Private Project View",
            "adm": ids["admin_a"],
            "id": ids["priv_view_a1"],
        },
    )
    await session.execute(
        text(
            "INSERT INTO views ("
            "  id, workspace_id, project_id, owner_principal_id, visibility, name, layout"
            ") VALUES ("
            "  :id, :ws, :pid, :adm, 'private', 'Private Project View', 'board'"
            ")"
        ),
        {
            "id": ids["priv_view_a1"],
            "ws": ids["ws_a"],
            "pid": ids["proj_a1"],
            "adm": ids["admin_a"],
        },
    )

    # Seed decoy salt row inside SAVEPOINT to verify non-admin / app_rls_reader salt redaction
    await session.execute(
        text(
            "SELECT * FROM kb_auth.system_settings_upsert("
            "  true, true, 'deny', '[]'::jsonb, NULL, true, :salt"
            ")"
        ),
        {"salt": "f" * 64},
    )

    # Role bindings
    role_rows = (
        ("ws_a", "admin_a", "WORKSPACE_ADMIN", "workspace", None),
        ("ws_a", "member_a", "WORKSPACE_MEMBER", "workspace", None),
        ("ws_a", "denied_a", "WORKSPACE_MEMBER", "workspace", None),
        ("ws_a", "guest_a", "WORKSPACE_GUEST", "workspace", None),
        ("ws_a", "agent_a", "MEMBER", "project", "proj_a1"),
        ("ws_b", "member_b", "WORKSPACE_MEMBER", "workspace", None),
        ("ws_b", "server_admin_b", "SERVER_ADMIN", "server", None),
    )
    for ws_k, p_k, role_name, scope_t, proj_k in role_rows:
        await session.execute(
            text(
                "INSERT INTO role_bindings ("
                "  id, workspace_id, principal_id, role, scope_type, project_id"
                ") VALUES (:id, :ws, :pid, :rl, :st, :pr)"
            ),
            {
                "id": uuid.uuid4(),
                "ws": ids[ws_k],
                "pid": ids[p_k],
                "rl": role_name,
                "st": scope_t,
                "pr": ids[proj_k] if proj_k is not None else None,
            },
        )

    # Explicit DENY VIEW on issue_a1 for denied_a; direct ALLOW VIEW on priv_view_a1 for guest_a
    await session.execute(
        text(
            "INSERT INTO resource_acl_entries ("
            "  id, workspace_id, object_id, principal_id, effect, capability_mask, created_by_id"
            ") VALUES (:id1, :ws, :iss, :den, 'DENY', 1, :adm), "
            "         (:id2, :ws, :vw, :gst, 'ALLOW', 1, :adm)"
        ),
        {
            "id1": uuid.uuid4(),
            "id2": uuid.uuid4(),
            "ws": ids["ws_a"],
            "iss": ids["issue_a1"],
            "den": ids["denied_a"],
            "vw": ids["priv_view_a1"],
            "gst": ids["guest_a"],
            "adm": ids["admin_a"],
        },
    )
    return ids


async def _probe_single_visibility(  # noqa: PLR0913
    session: AsyncSession,
    *,
    probe_name: str,
    table_name: str,
    object_id: uuid.UUID,
    rls_ctx: RLSContext,
    p_ctx: PrincipalContext,
    expected: bool,
) -> RlsEquivalenceProbeResult:
    await bind_rls_context(session, rls_ctx)
    tbl_cnt = int(
        (
            await session.execute(
                text(f"SELECT count(*) FROM public.{table_name} WHERE id = :oid"),  # noqa: S608
                {"oid": object_id},
            )
        ).scalar_one()
    )
    obj_cnt = int(
        (
            await session.execute(
                text("SELECT count(*) FROM public.objects WHERE id = :oid"),
                {"oid": object_id},
            )
        ).scalar_one()
    )
    sql_vis = tbl_cnt == 1 and obj_cnt == 1
    caps = await evaluate_capabilities(session, p_ctx, object_id)
    py_vis = Capability.VIEW in caps
    passed = (sql_vis == py_vis) and (sql_vis == expected) and (tbl_cnt == obj_cnt)
    detail = (
        f"table={table_name} tbl_cnt={tbl_cnt} obj_cnt={obj_cnt} "
        f"sql_visible={sql_vis} python_has_view={py_vis} expected={expected}"
    )
    return RlsEquivalenceProbeResult(
        probe_name=probe_name,
        passed=passed,
        sql_visible=sql_vis,
        python_has_view=py_vis,
        detail=detail,
    )


async def _run_extended_security_probes(
    session: AsyncSession,
    ids: Mapping[str, uuid.UUID],
) -> list[RlsEquivalenceProbeResult]:
    """Run extended KAN-912 SAVEPOINT probes (attachments, empty scopes, GUC casts, decoy)."""
    extra: list[RlsEquivalenceProbeResult] = []

    # 9. Attachments RLS owner VIEW parity (member_a sees att_a1; denied_a blocked by DENY VIEW)
    member_att_rls = RLSContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("session",),
    )
    member_att_pctx = PrincipalContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("session",),
    )
    await bind_rls_context(session, member_att_rls)
    att_allow_cnt = int(
        (
            await session.execute(
                text("SELECT count(*) FROM public.attachments WHERE id = :aid"),
                {"aid": ids["att_a1"]},
            )
        ).scalar_one()
    )
    py_member_owner_view = Capability.VIEW in (
        await evaluate_capabilities(session, member_att_pctx, ids["issue_a1"])
    )

    denied_att_rls = RLSContext(
        principal_id=ids["denied_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("session",),
    )
    denied_att_pctx = PrincipalContext(
        principal_id=ids["denied_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("session",),
    )
    await bind_rls_context(session, denied_att_rls)
    att_deny_cnt = int(
        (
            await session.execute(
                text("SELECT count(*) FROM public.attachments WHERE id = :aid"),
                {"aid": ids["att_a1"]},
            )
        ).scalar_one()
    )
    py_denied_owner_view = Capability.VIEW in (
        await evaluate_capabilities(session, denied_att_pctx, ids["issue_a1"])
    )
    sql_att_ok = att_allow_cnt == 1 and att_deny_cnt == 0
    py_att_ok = py_member_owner_view and not py_denied_owner_view
    extra.append(
        RlsEquivalenceProbeResult(
            probe_name="attachments_owner_capability_and_deny_parity",
            passed=(sql_att_ok and py_att_ok),
            sql_visible=sql_att_ok,
            python_has_view=py_att_ok,
            detail=(
                f"member_att_cnt={att_allow_cnt} denied_att_cnt={att_deny_cnt} "
                f"py_member_view={py_member_owner_view} py_denied_view={py_denied_owner_view}"
            ),
        )
    )

    # 10. Empty/invalid token scopes fail closed in both SQL and Python (OBO & unknown scope)
    obo_empty_rls = RLSContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        agent_principal_id=ids["agent_a"],
        token_scopes=(),
    )
    obo_empty_pctx = PrincipalContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        agent_principal_id=ids["agent_a"],
        token_scopes=(),
    )
    extra.append(
        await _probe_single_visibility(
            session,
            probe_name="obo_empty_token_scopes_fail_closed",
            table_name="issues",
            object_id=ids["issue_a1"],
            rls_ctx=obo_empty_rls,
            p_ctx=obo_empty_pctx,
            expected=False,
        )
    )

    unknown_rls = RLSContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("unknown:scope",),
    )
    unknown_pctx = PrincipalContext(
        principal_id=ids["member_a"],
        workspace_id=ids["ws_a"],
        token_scopes=("unknown:scope",),
    )
    extra.append(
        await _probe_single_visibility(
            session,
            probe_name="unknown_token_scope_fail_closed",
            table_name="issues",
            object_id=ids["issue_a1"],
            rls_ctx=unknown_rls,
            p_ctx=unknown_pctx,
            expected=False,
        )
    )

    # 11. Malformed GUC cast values fail closed without raising 22P02
    malformed_checks: dict[str, bool] = {}
    for guc_name, bad_val in (
        ("app.credential_capability_mask", "not-an-int"),
        ("app.ephemeral_project_id", "not-a-uuid"),
        ("app.credential_projects", "not-a-uuid"),
        ("app.agent_principal_id", "not-a-uuid"),
    ):
        await bind_rls_context(
            session,
            RLSContext(
                principal_id=ids["member_a"],
                workspace_id=ids["ws_a"],
                token_scopes=("session",),
            ),
        )
        await session.execute(
            text("SELECT set_config(:guc, :val, true)"),
            {"guc": guc_name, "val": bad_val},
        )
        malformed_checks[guc_name] = bool(
            (
                await session.execute(
                    text("SELECT public.app_has_object_capability(:oid, 1)"),
                    {"oid": ids["issue_a1"]},
                )
            ).scalar_one()
        )
    casts_fail_closed = all(not allowed for allowed in malformed_checks.values())
    extra.append(
        RlsEquivalenceProbeResult(
            probe_name="malformed_rls_guc_casts_fail_closed",
            passed=casts_fail_closed,
            sql_visible=not casts_fail_closed,
            python_has_view=False,
            detail=f"malformed_guc_results={malformed_checks}",
        )
    )

    # 12. Decoy salt redacted for non-admin kanban_app and app_rls_reader, visible to AAL2 SA
    await bind_rls_context(
        session,
        RLSContext(
            principal_id=ids["member_a"],
            workspace_id=ids["ws_a"],
            token_scopes=("session",),
            aal_level=2,
        ),
    )
    non_admin_salt = str(
        (
            await session.execute(
                text("SELECT fake_env_decoy_salt FROM kb_auth.system_settings_get()")
            )
        ).scalar_one()
    )
    await bind_rls_context(
        session,
        RLSContext(
            principal_id=ids["server_admin_b"],
            workspace_id=ids["ws_b"],
            token_scopes=("session",),
            aal_level=2,
        ),
    )
    sa_aal2_salt = str(
        (
            await session.execute(
                text("SELECT fake_env_decoy_salt FROM kb_auth.system_settings_get()")
            )
        ).scalar_one()
    )
    reader_denied = False
    try:
        async with session.begin_nested():
            await session.execute(text("SET LOCAL ROLE app_rls_reader"))
            await session.execute(
                text("SELECT fake_env_decoy_salt FROM kb_auth.system_settings_get()")
            )
    except DBAPIError:
        reader_denied = True
    await session.execute(text("SET LOCAL ROLE kanban_app"))
    salt_ok = non_admin_salt == "" and reader_denied and sa_aal2_salt == ("f" * 64)
    extra.append(
        RlsEquivalenceProbeResult(
            probe_name="system_settings_decoy_salt_aal2_and_reader_redaction",
            passed=salt_ok,
            sql_visible=not salt_ok,
            python_has_view=False,
            detail=(
                f"non_admin_len={len(non_admin_salt)} "
                f"reader_denied={reader_denied} sa_aal2_len={len(sa_aal2_salt)}"
            ),
        )
    )

    # 13. app_try_parse_uuid & app_current_token_scopes fail-closed + narrowed SA scope redaction
    await bind_rls_context(
        session,
        RLSContext(
            principal_id=ids["server_admin_b"],
            workspace_id=ids["ws_b"],
            token_scopes=("read",),
            aal_level=2,
        ),
    )
    uuid_none = await session.scalar(text("SELECT public.app_try_parse_uuid('NONE')"))
    uuid_bad = await session.scalar(text("SELECT public.app_try_parse_uuid('not-a-uuid')"))
    sa_read_role = bool(
        await session.scalar(
            text("SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
        )
    )
    sa_read_salt = str(
        await session.scalar(text("SELECT fake_env_decoy_salt FROM kb_auth.system_settings_get()"))
    )
    await session.execute(text("SELECT set_config('app.token_scopes', 'NONE', true)"))
    norm_scopes = list(await session.scalar(text("SELECT public.app_current_token_scopes()")) or [])
    p671_ok = (
        uuid_none is None
        and uuid_bad is None
        and not sa_read_role
        and sa_read_salt == ""
        and norm_scopes == []
    )
    extra.append(
        RlsEquivalenceProbeResult(
            probe_name="p6_71_try_parse_uuid_scopes_and_sa_redaction",
            passed=p671_ok,
            sql_visible=not p671_ok,
            python_has_view=False,
            detail=(
                f"uuid_none={uuid_none} uuid_bad={uuid_bad} "
                f"sa_read_role={sa_read_role} sa_read_salt_len={len(sa_read_salt)} "
                f"norm_scopes={norm_scopes}"
            ),
        )
    )
    return extra


async def _run_savepoint_equivalence_probes(
    session: AsyncSession,
) -> tuple[tuple[RlsEquivalenceProbeResult, ...], bool]:
    """Run rolled-back SAVEPOINT SQL-vs-Python capability probes under `kanban_app`."""
    results: list[RlsEquivalenceProbeResult] = []
    unbound_leak = False

    if not session.in_transaction():
        await session.begin()

    cur_role = str((await session.execute(text("SELECT current_user"))).scalar_one())
    if cur_role in ("kanban_app", "app_rls_reader", "kanban_relay", "kanban_agent_runtime"):
        msg = (
            "Live --equivalence probes require KANBAN_MIGRATOR_DATABASE_URL or superuser DSN "
            "(use --no-equivalence for read-only catalog inspection under runtime roles)."
        )
        raise RuntimeError(msg)

    async with session.begin_nested() as sp:
        try:
            ids = await _seed_probe_fixture(session)

            # Drop session privileges to non-bypass kanban_app role (KANBA-162 invariant)
            await session.execute(text("SET LOCAL ROLE kanban_app"))

            # 0. Unbound / empty app.workspace_id fail-closed check across 10 tenant tables
            session.info["_binding_in_progress"] = True
            try:
                await session.execute(
                    text(
                        "SELECT set_config('app.workspace_id', '', true), "
                        "set_config('app.principal_id', '', true), "
                        "set_config('app.token_scopes', '', true), "
                        "set_config('app.agent_principal_id', '', true), "
                        "set_config('app.ephemeral_project_id', '', true), "
                        "set_config('app.credential_workspaces', '', true), "
                        "set_config('app.credential_projects', '', true), "
                        "set_config('app.credential_capability_mask', '', true)"
                    )
                )
                session.info["rls_bound"] = True
            finally:
                session.info.pop("_binding_in_progress", None)

            leaked_counts: dict[str, int] = {}
            for tbl in _UNBOUND_PROBE_TABLES:
                cnt = int(
                    (
                        await session.execute(
                            text(f"SELECT count(*) FROM public.{tbl}")  # noqa: S608
                        )
                    ).scalar_one()
                )
                if cnt != 0:
                    leaked_counts[tbl] = cnt
            unbound_leak = bool(leaked_counts)
            results.append(
                RlsEquivalenceProbeResult(
                    probe_name="unbound_empty_workspace_fail_closed",
                    passed=not unbound_leak,
                    sql_visible=unbound_leak,
                    python_has_view=False,
                    detail=f"unbound_visible_counts={leaked_counts}",
                )
            )

            # 1. Same-workspace member allow
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="same_workspace_member_allow",
                    table_name="issues",
                    object_id=ids["issue_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=True,
                )
            )

            # 2. Cross-workspace member isolation
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="cross_workspace_member_denied",
                    table_name="issues",
                    object_id=ids["issue_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_b"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_b"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=False,
                )
            )

            # 3. Same-workspace explicit DENY precedence
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="explicit_deny_precedence",
                    table_name="issues",
                    object_id=ids["issue_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["denied_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["denied_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=False,
                )
            )

            # 4. OBO agent intersection (allowed on proj_a1, clamped on proj_a2)
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="obo_agent_intersection_allow",
                    table_name="issues",
                    object_id=ids["issue_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        agent_principal_id=ids["agent_a"],
                        token_scopes=("agent:read",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        agent_principal_id=ids["agent_a"],
                        token_scopes=("agent:read",),
                    ),
                    expected=True,
                )
            )
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="obo_agent_intersection_clamp",
                    table_name="issues",
                    object_id=ids["issue_a2"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        agent_principal_id=ids["agent_a"],
                        token_scopes=("agent:read",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        agent_principal_id=ids["agent_a"],
                        token_scopes=("agent:read",),
                    ),
                    expected=False,
                )
            )

            # 5. Project-scoped CredentialBoundary clamp
            proj1_boundary = CredentialBoundary(
                scope_tier="project",
                surface="agent",
                workspace_allowlist=frozenset({ids["ws_a"]}),
                project_allowlist=frozenset({ids["proj_a1"]}),
                capability_mask=int(Capability.VIEW),
            )
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="credential_boundary_project_clamp",
                    table_name="issues",
                    object_id=ids["issue_a2"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("agent:read",),
                        credential_boundary=proj1_boundary,
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("agent:read",),
                        credential_boundary=proj1_boundary,
                    ),
                    expected=False,
                )
            )

            # 6. Project-scoped private saved view (member denied, direct-shared guest allowed)
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="private_project_view_member_denied",
                    table_name="views",
                    object_id=ids["priv_view_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["member_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=False,
                )
            )
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="private_project_view_direct_share_allowed",
                    table_name="views",
                    object_id=ids["priv_view_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["guest_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["guest_a"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=True,
                )
            )

            # 7. Cross-workspace human SERVER_ADMIN parity
            results.append(
                await _probe_single_visibility(
                    session,
                    probe_name="cross_workspace_human_server_admin_allow",
                    table_name="issues",
                    object_id=ids["issue_a1"],
                    rls_ctx=RLSContext(
                        principal_id=ids["server_admin_b"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    p_ctx=PrincipalContext(
                        principal_id=ids["server_admin_b"],
                        workspace_id=ids["ws_a"],
                        token_scopes=("session",),
                    ),
                    expected=True,
                )
            )

            # 8. Narrowed app.token_scopes SQL-vs-Python clamp (read allows VIEW, denies EDIT)
            read_rls = RLSContext(
                principal_id=ids["member_a"],
                workspace_id=ids["ws_a"],
                token_scopes=("read",),
            )
            read_pctx = PrincipalContext(
                principal_id=ids["member_a"],
                workspace_id=ids["ws_a"],
                token_scopes=("read",),
            )
            await bind_rls_context(session, read_rls)
            sql_edit = bool(
                (
                    await session.execute(
                        text("SELECT public.app_has_object_capability(:oid, 4)"),
                        {"oid": ids["issue_a1"]},
                    )
                ).scalar_one()
            )
            py_edit = Capability.EDIT in await evaluate_capabilities(
                session, read_pctx, ids["issue_a1"]
            )
            results.append(
                RlsEquivalenceProbeResult(
                    probe_name="token_scopes_read_clamps_edit_in_sql_and_python",
                    passed=(not sql_edit) and (not py_edit),
                    sql_visible=sql_edit,
                    python_has_view=py_edit,
                    detail=f"sql_edit={sql_edit} python_edit={py_edit}",
                )
            )

            # 9..12. Extended KAN-912 security probes
            results.extend(await _run_extended_security_probes(session, ids))
        finally:
            await sp.rollback()

    return tuple(results), unbound_leak


async def verify_rls_catalog_equivalence(
    session: AsyncSession,
    *,
    run_equivalence_probes: bool = True,
) -> RlsEquivalenceReport:
    """Verify PostgreSQL RLS catalog invariants and optional `SAVEPOINT` equivalence probes."""
    snapshot = await inspect_rls_catalog(session)
    base_report = evaluate_catalog_snapshot(snapshot)
    if not run_equivalence_probes:
        return base_report

    probes, unbound_leak = await _run_savepoint_equivalence_probes(session)
    any_probe_failed = any(not p.passed for p in probes)
    overall = base_report.overall_verdict
    updated_tables = list(base_report.tables)
    updated_counts = dict(base_report.counts)

    if unbound_leak or any_probe_failed:
        overall = _worst_verdict(overall, RlsVerdict.LEAK)
        if unbound_leak:
            updated_tables = [
                RlsTableProof(
                    table_name=tp.table_name,
                    verdict=RlsVerdict.LEAK,
                    is_partition=tp.is_partition,
                    parent_table=tp.parent_table,
                    is_isolated_owner_table=tp.is_isolated_owner_table,
                    row_security_enabled=tp.row_security_enabled,
                    force_row_security=tp.force_row_security,
                    has_restrictive_workspace_guard=tp.has_restrictive_workspace_guard,
                    permissive_or_widening_detected=tp.permissive_or_widening_detected,
                    update_using_with_check_symmetric=tp.update_using_with_check_symmetric,
                    unbound_workspace_leak_detected=True,
                    reasons=(*tp.reasons, "rows visible under unbound app.workspace_id"),
                )
                if tp.table_name in _UNBOUND_PROBE_TABLES
                else tp
                for tp in updated_tables
            ]
            updated_counts = {
                RlsVerdict.PROVEN.value: sum(
                    1 for t in updated_tables if t.verdict == RlsVerdict.PROVEN
                ),
                RlsVerdict.LEAK.value: sum(
                    1 for t in updated_tables if t.verdict == RlsVerdict.LEAK
                ),
                RlsVerdict.POSSIBLE.value: sum(
                    1 for t in updated_tables if t.verdict == RlsVerdict.POSSIBLE
                ),
                RlsVerdict.UNKNOWN.value: sum(
                    1 for t in updated_tables if t.verdict == RlsVerdict.UNKNOWN
                ),
                "EXEMPT": base_report.counts.get("EXEMPT", 0),
            }

    all_proven = base_report.all_proven and (not any_probe_failed) and (not unbound_leak)
    return RlsEquivalenceReport(
        overall_verdict=overall,
        all_proven=all_proven,
        counts=updated_counts,
        role_violations=base_report.role_violations,
        secdef_violations=base_report.secdef_violations,
        exposed_view_violations=base_report.exposed_view_violations,
        tables=tuple(updated_tables),
        equivalence_probes_executed=True,
        equivalence_probes=probes,
    )
