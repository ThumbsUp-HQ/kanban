# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""PostgreSQL 4-verdict `pgrls` catalog & SQL-vs-Python capability equivalence prover (KAN-855).

Security and Layering Contract:
- This module imports `database.rls` and `kanban.security.permissions`, so it MUST NOT be
  re-exported from `kanban/security/lemmas/__init__.py` (preserving `mcp -/-> database` in
  `import-linter`).
- Evaluates every non-exempt `public` table/partition into a 4-valued verdict:
  `PROVEN`, `LEAK`, `POSSIBLE`, or `UNKNOWN`.
- Executes `SAVEPOINT`-isolated live equivalence probes under `SET LOCAL ROLE kanban_app`
  (`FORCE ROW LEVEL SECURITY` active) verifying `LEM_PYTHON_SQL_CAPABILITY_EQUIVALENCE`
  with zero persistent database mutations.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, Protocol

from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.security.lemmas.primitives import Capability, CredentialBoundary
from kanban.security.permissions import evaluate_capabilities
from kanban.security.rls_bridge import RLSContext, bind_rls_context, inspect_rls_catalog

if TYPE_CHECKING:
    from collections.abc import Sequence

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
_APP_TARGET_ROLES: Final[frozenset[str]] = frozenset({"public", "kanban_app", "app_rls_reader"})
_ISOLATED_OWNER_ROLES: Final[frozenset[str]] = frozenset({"kb_auth_owner", "kb_infra_owner"})
_PRIVILEGED_VIEW_OWNERS: Final[frozenset[str]] = frozenset(
    {"kb_auth_owner", "kb_infra_owner", "kanban_migrator", "kanban_relay"}
)
_CAPABILITY_GATED_OBJECT_TABLES: Final[frozenset[str]] = frozenset(
    {"objects", "projects", "issues", "docs", "pages", "stickies", "views"}
)
_CRUD_COMMANDS: Final[tuple[str, ...]] = ("SELECT", "INSERT", "UPDATE", "DELETE")
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")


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


def _normalize_sql_expr(expr: str | None) -> str:
    if expr is None:
        return ""
    lowered = expr.lower().replace("public.", "")
    return _WHITESPACE_RE.sub(" ", lowered).strip()


_SPECIAL_TABLE_SUBSTRINGS: Final[dict[str, str]] = {
    "workspaces": "id = app_current_workspace_id()",
    "comment_reactions": "ic.workspace_id = app_current_workspace_id()",
    "local_admin_credentials": "principal_id = any (app_effective_principal_set())",
}


def _strip_outer_parens(expr: str) -> str:
    cur = expr.strip()
    while len(cur) >= 2 and cur[0] == "(" and cur[-1] == ")":  # noqa: PLR2004
        depth = 0
        in_quote = False
        wraps_all = True
        for idx, ch in enumerate(cur):
            if ch == "'":
                in_quote = not in_quote
            elif not in_quote:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0 and idx < len(cur) - 1:
                        wraps_all = False
                        break
        if not wraps_all:
            break
        cur = cur[1:-1].strip()
    return cur


def _split_top_level_op(expr: str, op: str) -> list[str]:
    stripped = _strip_outer_parens(expr)
    token = f" {op} "
    parts: list[str] = []
    depth = 0
    in_quote = False
    last = 0
    idx = 0
    limit = len(stripped)
    while idx < limit:
        ch = stripped[idx]
        if ch == "'":
            in_quote = not in_quote
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and stripped.startswith(token, idx):
                parts.append(stripped[last:idx].strip())
                idx += len(token)
                last = idx
                continue
        idx += 1
    parts.append(stripped[last:].strip())
    return parts


def _nullable_leaf_holds(
    leaf: str,
    *,
    is_with_check: bool,
    has_nonnull_ws_guard: bool,
) -> bool:
    if "workspace_id = app_current_workspace_id()" in leaf:
        return True
    if "workspace_id is null" not in leaf:
        return False
    if is_with_check:
        return "app_principal_has_role(" in leaf
    return (
        has_nonnull_ws_guard
        or "scope_kind = 'system'" in leaf
        or "scope_tier = 'global'" in leaf
        or "app_principal_has_role(" in leaf
    )


def _leaf_predicate_holds(
    table: _TableSnapshotProto,
    leaf: str,
    *,
    is_with_check: bool,
    has_nonnull_ws_guard: bool,
) -> bool:
    if not leaf or leaf in ("true", "1 = 1", "1=1"):
        return False
    if is_with_check and leaf == "false":
        return True

    special_needle = _SPECIAL_TABLE_SUBSTRINGS.get(table.table_name)
    if special_needle is not None:
        return special_needle in leaf

    if not table.has_workspace_id:
        is_read_only = all(
            p not in table.kanban_app_privileges for p in ("INSERT", "UPDATE", "DELETE")
        )
        return is_read_only and "app_current_workspace_id() is not null" in leaf

    if table.workspace_id_nullable:
        return _nullable_leaf_holds(
            leaf,
            is_with_check=is_with_check,
            has_nonnull_ws_guard=has_nonnull_ws_guard,
        )
    return "workspace_id = app_current_workspace_id()" in leaf


def _nullable_conjunction_holds(
    conjuncts: list[str],
    *,
    is_with_check: bool,
    ws_nonnull: bool,
) -> bool:
    has_null_or_global = any(
        "workspace_id is null" in c or "scope_kind = 'system'" in c or "scope_tier = 'global'" in c
        for c in conjuncts
    )
    if not has_null_or_global:
        return False
    has_role_guard = any("app_principal_has_role(" in c for c in conjuncts)
    if is_with_check:
        return has_role_guard
    has_sys_tag = any(
        "scope_kind = 'system'" in c or "scope_tier = 'global'" in c for c in conjuncts
    )
    return ws_nonnull or has_sys_tag or has_role_guard


def _eval_predicate_tree(
    table: _TableSnapshotProto,
    expr: str,
    *,
    is_with_check: bool,
    has_nonnull_ws_guard: bool = False,
) -> bool:
    stripped = _strip_outer_parens(expr)
    if not stripped:
        return False
    conjuncts = _split_top_level_op(stripped, "and")
    if len(conjuncts) > 1:
        ws_nonnull = has_nonnull_ws_guard or any(
            "app_current_workspace_id() is not null" in c for c in conjuncts
        )
        if any(_strip_outer_parens(c) in ("1 = 1", "1=1") for c in conjuncts):
            return False
        if table.workspace_id_nullable and _nullable_conjunction_holds(
            conjuncts, is_with_check=is_with_check, ws_nonnull=ws_nonnull
        ):
            return True
        return any(
            _eval_predicate_tree(
                table, c, is_with_check=is_with_check, has_nonnull_ws_guard=ws_nonnull
            )
            for c in conjuncts
        )
    disjuncts = _split_top_level_op(stripped, "or")
    if len(disjuncts) > 1:
        return all(
            _eval_predicate_tree(
                table,
                d,
                is_with_check=is_with_check,
                has_nonnull_ws_guard=has_nonnull_ws_guard,
            )
            for d in disjuncts
        )
    return _leaf_predicate_holds(
        table,
        stripped,
        is_with_check=is_with_check,
        has_nonnull_ws_guard=has_nonnull_ws_guard,
    )


def _is_recognized_workspace_predicate(
    table: _TableSnapshotProto,
    expr: str | None,
    *,
    is_with_check: bool,
) -> bool:
    """Return True iff SQL policy expression enforces a recognized tenant/principal guard."""
    norm = _normalize_sql_expr(expr)
    if not norm or norm == "true":
        return False
    return _eval_predicate_tree(table, norm, is_with_check=is_with_check)


def _policy_applies_to_cmd(policy: _PolicyEntryProto, cmd: str) -> bool:
    return policy.cmd in ("ALL", cmd)


def _has_valid_restrictive_guard(
    table: _TableSnapshotProto,
    restrictive_policies: list[_PolicyEntryProto],
) -> bool:
    needs_app = bool(table.kanban_app_privileges)
    needs_reader = bool(table.app_rls_reader_privileges)
    for pol in restrictive_policies:
        if pol.cmd != "ALL":
            continue
        pol_roles = set(pol.roles)
        covers_app = (not needs_app) or bool(pol_roles & {"public", "kanban_app"})
        covers_rdr = (not needs_reader) or bool(pol_roles & {"public", "app_rls_reader"})
        if not (covers_app and covers_rdr):
            continue
        qual_ok = _is_recognized_workspace_predicate(table, pol.qual, is_with_check=False)
        eff_wc = pol.with_check if pol.with_check is not None else pol.qual
        wc_ok = _is_recognized_workspace_predicate(table, eff_wc, is_with_check=True)
        if qual_ok and wc_ok:
            return True
    return False


def _audit_update_symmetry(
    table: _TableSnapshotProto,
    app_policies: list[_PolicyEntryProto],
    *,
    has_restrictive: bool,
) -> tuple[bool, RlsVerdict, list[str]]:
    if "UPDATE" not in table.kanban_app_privileges:
        return True, RlsVerdict.PROVEN, []
    symmetric = True
    verdict = RlsVerdict.PROVEN
    reasons: list[str] = []
    for pol in app_policies:
        if pol.cmd not in ("UPDATE", "ALL"):
            continue
        eff_wc = pol.with_check if pol.with_check is not None else pol.qual
        norm_wc = _normalize_sql_expr(eff_wc)
        qual_has_ws = _is_recognized_workspace_predicate(table, pol.qual, is_with_check=False)
        wc_has_ws = _is_recognized_workspace_predicate(table, eff_wc, is_with_check=True)
        tautological_wc = not norm_wc or norm_wc in ("true", "1 = 1", "1=1")
        if (
            tautological_wc
            or (qual_has_ws and not wc_has_ws)
            or (not has_restrictive and not wc_has_ws)
        ):
            symmetric = False
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            reasons.append(f"asymmetric or unguarded UPDATE WITH CHECK on policy {pol.policy_name}")
    return symmetric, verdict, reasons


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
        if "app_has_object_capability(" not in _normalize_sql_expr(pol.qual):
            widened = True
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            reasons.append(
                f"capability-gated object table {table.table_name} has PERMISSIVE SELECT policy "
                f"{pol.policy_name} bypassing app_has_object_capability"
            )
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
            if _normalize_sql_expr(expr_to_check) == "true":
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
        has_privs = bool(table.kanban_app_privileges or table.app_rls_reader_privileges)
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

    app_policies = [p for p in effective_policies if set(p.roles) & _APP_TARGET_ROLES]
    restrictive_policies = [p for p in app_policies if not p.permissive]
    permissive_policies = [p for p in app_policies if p.permissive]
    has_restrictive = _has_valid_restrictive_guard(table, restrictive_policies)

    # PostgreSQL leaf partitions do not inherit parent RLS policies on direct SELECT;
    # 0 direct policies + ENABLE/FORCE RLS enforces kernel default-deny on direct partition queries.
    if table.is_partition and not app_policies and parent_has_restrictive:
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


_ALLOWED_ROLE_MEMBERSHIPS: Final[dict[str, frozenset[str]]] = {
    # kanban_app may drop privileges to read-only app_rls_reader via SET LOCAL ROLE
    # (e.g. Sparkle RAG retrieval); app_rls_reader itself must hold zero memberships.
    "kanban_app": frozenset({"app_rls_reader"}),
    "app_rls_reader": frozenset(),
}


def _audit_role_snapshots(snapshot: _CatalogSnapshotProto) -> tuple[RlsVerdict, list[str]]:
    verdict = RlsVerdict.PROVEN
    role_violations: list[str] = []
    roles_by_name = {r.role_name: r for r in snapshot.roles}
    for required_role in ("kanban_app", "app_rls_reader"):
        r_snap = roles_by_name.get(required_role)
        if r_snap is None:
            role_violations.append(f"missing required non-bypass role {required_role}")
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
            continue
        if r_snap.is_superuser or r_snap.can_bypass_rls or r_snap.can_create_role:
            role_violations.append(
                f"role {required_role} possesses forbidden superuser/bypassrls/createrole flag"
            )
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
        unexpected_memberships = sorted(
            set(r_snap.member_of) - _ALLOWED_ROLE_MEMBERSHIPS[required_role]
        )
        if unexpected_memberships:
            role_violations.append(
                f"role {required_role} inherits unexpected memberships: {unexpected_memberships}"
            )
            verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
    return verdict, role_violations


def _audit_secdef_and_views(
    snapshot: _CatalogSnapshotProto,
) -> tuple[RlsVerdict, list[str], list[str]]:
    verdict = RlsVerdict.PROVEN
    secdef_violations: list[str] = []
    view_violations: list[str] = []
    for fn in snapshot.security_definer_functions:
        sig = f"{fn.schema_name}.{fn.func_name}({fn.identity_args})"
        if not fn.pinned_search_path:
            secdef_violations.append(f"{sig}: missing safe pinned search_path")
            verdict = _worst_verdict(verdict, RlsVerdict.POSSIBLE)
        if fn.public_can_execute:
            secdef_violations.append(f"{sig}: PUBLIC retains EXECUTE privilege")
            verdict = _worst_verdict(verdict, RlsVerdict.POSSIBLE)

    for vw in snapshot.views:
        if not vw.app_accessible:
            continue
        relkind = getattr(vw, "relkind", "v")
        if relkind == "m":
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
        parent_restrictive = False
        if tbl.is_partition and tbl.parent_table and tbl.parent_table in tables_by_name:
            parent_tbl = tables_by_name[tbl.parent_table]
            parent_app_rest = [
                p
                for p in parent_tbl.policies
                if not p.permissive and (set(p.roles) & _APP_TARGET_ROLES)
            ]
            parent_restrictive = _has_valid_restrictive_guard(parent_tbl, parent_app_rest)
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


async def _run_savepoint_equivalence_probes(
    session: AsyncSession,
) -> tuple[tuple[RlsEquivalenceProbeResult, ...], bool]:
    """Run rolled-back SAVEPOINT SQL-vs-Python capability probes under `kanban_app`."""
    results: list[RlsEquivalenceProbeResult] = []
    unbound_leak = False

    if not session.in_transaction():
        await session.begin()

    cur_role = str((await session.execute(text("SELECT current_user"))).scalar_one())
    if cur_role in ("kanban_app", "app_rls_reader", "kanban_relay"):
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

            # 0. Unbound / empty app.workspace_id fail-closed check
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
            for tbl in ("workspaces", "objects", "issues", "views", "notifications"):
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
                if tp.table_name in ("workspaces", "objects", "issues", "views", "notifications")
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
