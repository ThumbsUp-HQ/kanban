"""Standard SMT-LIB v2.6 (QF_BV) exporter for security lemmas and catalogs.

Serializes LemmaSpec obligations into standalone `(set-logic QF_BV)` scripts so
external theorem provers (`z3 -smt2`, `cvc5 --lang smt2`) can cross-audit every
platform lemma offline with zero runtime Python wheel coupling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kanban.security.lemmas.ast import (
    BitVecConst,
    BitVecVar,
    BoolConst,
    BoolVar,
    EntityVar,
    EnumVar,
    FinSetVar,
    SymAnd,
    SymBitAnd,
    SymBitNot,
    SymBitOr,
    SymEq,
    SymExpr,
    SymIff,
    SymImplies,
    SymInSet,
    SymNot,
    SymOr,
    SymSubmask,
    SymSubset,
    SymUle,
    SymUlt,
    collect_variables,
    domain_constraints_for_vars,
)

if TYPE_CHECKING:
    from kanban.security.lemmas.dag import LemmaDAG
    from kanban.security.lemmas.types import LemmaSpec

__all__ = [
    "export_catalog_smt2",
    "export_lemma_smt2",
    "expr_to_smt2",
]


def _bv_literal(value: int, width: int) -> str:
    return f"(_ bv{value} {width})"


def expr_to_smt2(expr: SymExpr) -> str:  # noqa: C901, PLR0911, PLR0912
    """Translate a SymExpr AST node into a well-typed SMT-LIB v2.6 QF_BV term."""
    match expr:
        case BoolConst(value=val):
            return "true" if val else "false"
        case BoolVar(name=name):
            return name
        case BitVecConst(value=val, width=width):
            return _bv_literal(val, width)
        case (
            BitVecVar(name=name) | EnumVar(name=name) | EntityVar(name=name) | FinSetVar(name=name)
        ):
            return name
        case SymNot(operand=op):
            return f"(not {expr_to_smt2(op)})"
        case SymAnd(operands=ops):
            if len(ops) == 1:
                return expr_to_smt2(ops[0])
            inner = " ".join(expr_to_smt2(o) for o in ops)
            return f"(and {inner})"
        case SymOr(operands=ops):
            if len(ops) == 1:
                return expr_to_smt2(ops[0])
            inner = " ".join(expr_to_smt2(o) for o in ops)
            return f"(or {inner})"
        case SymImplies(antecedent=ant, consequent=cons):
            return f"(=> {expr_to_smt2(ant)} {expr_to_smt2(cons)})"
        case SymIff(left=left, right=right):
            return f"(= {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymEq(left=left, right=right):
            return f"(= {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymBitAnd(left=left, right=right):
            return f"(bvand {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymBitOr(left=left, right=right):
            return f"(bvor {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymBitNot(operand=op):
            return f"(bvnot {expr_to_smt2(op)})"
        case SymSubmask(sub=sub, sup=sup) | SymSubset(subset_expr=sub, superset_expr=sup):
            zero = _bv_literal(0, sub.bit_width)
            return f"(= (bvand {expr_to_smt2(sub)} (bvnot {expr_to_smt2(sup)})) {zero})"
        case SymUlt(left=left, right=right):
            return f"(bvult {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymUle(left=left, right=right):
            return f"(bvule {expr_to_smt2(left)} {expr_to_smt2(right)})"
        case SymInSet(element=el, finset=fs):
            u_width = fs.bit_width
            pad = u_width - el.bit_width
            shifted_idx = f"((_ zero_extend {pad}) {expr_to_smt2(el)})"
            one = _bv_literal(1, u_width)
            zero = _bv_literal(0, u_width)
            return f"(not (= (bvand {expr_to_smt2(fs)} (bvshl {one} {shifted_idx})) {zero}))"


def export_lemma_smt2(spec: LemmaSpec) -> str:
    """Export a single LemmaSpec as a refutation-mode SMT-LIB v2.6 QF_BV script.

    An `unsat` verdict from `z3 -smt2` or `cvc5` confirms the lemma holds across
    all valid assignments.
    """
    variables = collect_variables(*spec.assumptions, spec.obligation)
    domain_guards = domain_constraints_for_vars(variables)

    lines: list[str] = [
        f"; Lemma ID: {spec.lemma_id}",
        f"; Tier: {spec.tier.value} | Domain: {spec.domain.value}",
        f"; Spec SHA-256: {spec.spec_sha256}",
        "(set-logic QF_BV)",
    ]

    for name, var in variables.items():
        if isinstance(var, BoolVar):
            lines.append(f"(declare-const {name} Bool)")
        else:
            lines.append(f"(declare-const {name} (_ BitVec {var.bit_width}))")

    lines.extend(f"(assert {expr_to_smt2(guard)})" for guard in domain_guards)
    lines.extend(f"(assert {expr_to_smt2(assumption)})" for assumption in spec.assumptions)

    lines.append(f"(assert (not {expr_to_smt2(spec.obligation)}))")
    lines.append("(check-sat)")
    lines.append("(exit)")
    return "\n".join(lines) + "\n"


def export_catalog_smt2(dag: LemmaDAG) -> dict[str, str]:
    """Export every lemma in topological order to `{lemma_id: smt2_script}`."""
    return {spec.lemma_id: export_lemma_smt2(spec) for spec in dag.topological_specs()}
