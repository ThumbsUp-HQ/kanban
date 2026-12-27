"""Standard SMT-LIB v2.6 (QF_BV) exporter for security lemmas and catalogs.

Serializes LemmaSpec obligations into standalone `(set-logic QF_BV)` scripts so
external theorem provers (`z3 -smt2`, `cvc5 --lang smt2`) can cross-audit every
platform lemma (both companion non-vacuity `sat` and refutation `unsat`) offline
with zero runtime Python wheel coupling.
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
    _validate_identifier,
    collect_variables,
    domain_constraints_for_vars,
)
from kanban.security.lemmas.dag import compute_reflected_constants_sha256
from kanban.security.lemmas.prover import extract_obligation_antecedents

if TYPE_CHECKING:
    from kanban.security.lemmas.dag import LemmaDAG
    from kanban.security.lemmas.types import LemmaSpec

__all__ = [
    "export_catalog_smt2",
    "export_lemma_smt2",
    "expr_to_smt2",
    "format_smt2_identifier",
]


def _validate_smt2_header_token(label: str, value: str) -> str:
    """Reject C0/C1 controls, Unicode line separators, or parentheses in header metadata."""
    if not value or any(
        ord(ch) < 0x20  # noqa: PLR2004
        or (0x7F <= ord(ch) <= 0x9F)  # noqa: PLR2004
        or ch in ("(", ")", "\u2028", "\u2029")
        for ch in value
    ):
        msg = f"Invalid SMT-LIB2 header token for {label}: {value!r}"
        raise ValueError(msg)
    return value


def format_smt2_identifier(name: str, *, quote: bool = False) -> str:
    """Validate an AST variable identifier for SMT-LIB v2.6 (with optional pipe quoting)."""
    raw_name: object = name
    if not isinstance(raw_name, str) or not raw_name:
        msg = f"Invalid SMT-LIB2 identifier: {raw_name!r}"
        raise ValueError(msg)
    if any(
        ord(ch) < 0x20 or ord(ch) >= 0x7F or ch in ("|", "\\")  # noqa: PLR2004
        for ch in name
    ):
        msg = f"Forbidden character in SMT-LIB2 identifier: {name!r}"
        raise ValueError(msg)
    if quote:
        return f"|{name}|"
    _validate_identifier(name)
    return name


def _bv_literal(value: int, width: int) -> str:
    return f"(_ bv{value} {width})"


def expr_to_smt2(expr: SymExpr, *, quote_identifiers: bool = False) -> str:  # noqa: C901, PLR0911, PLR0912
    """Translate a SymExpr AST node into a well-typed SMT-LIB v2.6 QF_BV term."""
    match expr:
        case BoolConst(value=val):
            return "true" if val else "false"
        case BoolVar(name=name):
            return format_smt2_identifier(name, quote=quote_identifiers)
        case BitVecConst(value=val, width=width):
            return _bv_literal(val, width)
        case (
            BitVecVar(name=name) | EnumVar(name=name) | EntityVar(name=name) | FinSetVar(name=name)
        ):
            return format_smt2_identifier(name, quote=quote_identifiers)
        case SymNot(operand=op):
            return f"(not {expr_to_smt2(op, quote_identifiers=quote_identifiers)})"
        case SymAnd(operands=ops):
            if len(ops) == 1:
                return expr_to_smt2(ops[0], quote_identifiers=quote_identifiers)
            inner = " ".join(expr_to_smt2(o, quote_identifiers=quote_identifiers) for o in ops)
            return f"(and {inner})"
        case SymOr(operands=ops):
            if len(ops) == 1:
                return expr_to_smt2(ops[0], quote_identifiers=quote_identifiers)
            inner = " ".join(expr_to_smt2(o, quote_identifiers=quote_identifiers) for o in ops)
            return f"(or {inner})"
        case SymImplies(antecedent=ant, consequent=cons):
            ant_s = expr_to_smt2(ant, quote_identifiers=quote_identifiers)
            cons_s = expr_to_smt2(cons, quote_identifiers=quote_identifiers)
            return f"(=> {ant_s} {cons_s})"
        case SymIff(left=left, right=right) | SymEq(left=left, right=right):
            left_s = expr_to_smt2(left, quote_identifiers=quote_identifiers)
            right_s = expr_to_smt2(right, quote_identifiers=quote_identifiers)
            return f"(= {left_s} {right_s})"
        case SymBitAnd(left=left, right=right):
            left_s = expr_to_smt2(left, quote_identifiers=quote_identifiers)
            right_s = expr_to_smt2(right, quote_identifiers=quote_identifiers)
            return f"(bvand {left_s} {right_s})"
        case SymBitOr(left=left, right=right):
            left_s = expr_to_smt2(left, quote_identifiers=quote_identifiers)
            right_s = expr_to_smt2(right, quote_identifiers=quote_identifiers)
            return f"(bvor {left_s} {right_s})"
        case SymBitNot(operand=op):
            return f"(bvnot {expr_to_smt2(op, quote_identifiers=quote_identifiers)})"
        case SymSubmask(sub=sub, sup=sup) | SymSubset(subset_expr=sub, superset_expr=sup):
            zero = _bv_literal(0, sub.bit_width)
            sub_s = expr_to_smt2(sub, quote_identifiers=quote_identifiers)
            sup_s = expr_to_smt2(sup, quote_identifiers=quote_identifiers)
            return f"(= (bvand {sub_s} (bvnot {sup_s})) {zero})"
        case SymUlt(left=left, right=right):
            left_s = expr_to_smt2(left, quote_identifiers=quote_identifiers)
            right_s = expr_to_smt2(right, quote_identifiers=quote_identifiers)
            return f"(bvult {left_s} {right_s})"
        case SymUle(left=left, right=right):
            left_s = expr_to_smt2(left, quote_identifiers=quote_identifiers)
            right_s = expr_to_smt2(right, quote_identifiers=quote_identifiers)
            return f"(bvule {left_s} {right_s})"
        case SymInSet(element=el, finset=fs):
            u_width = fs.bit_width
            pad = u_width - el.bit_width
            if pad < 0:
                msg = f"SymInSet element bit_width {el.bit_width} exceeds finset width {u_width}"
                raise ValueError(msg)
            el_smt = expr_to_smt2(el, quote_identifiers=quote_identifiers)
            shifted_idx = el_smt if pad == 0 else f"((_ zero_extend {pad}) {el_smt})"
            one = _bv_literal(1, u_width)
            zero = _bv_literal(0, u_width)
            fs_smt = expr_to_smt2(fs, quote_identifiers=quote_identifiers)
            return f"(not (= (bvand {fs_smt} (bvshl {one} {shifted_idx})) {zero}))"


def export_lemma_smt2(  # noqa: PLR0913
    spec: LemmaSpec,
    *,
    merkle_sha256: str | None = None,
    reflected_constants_sha256: str | None = None,
    catalog_merkle_root: str | None = None,
    include_non_vacuity: bool = True,
    quote_identifiers: bool = False,
) -> str:
    """Export a single LemmaSpec as an SMT-LIB v2.6 QF_BV script.

    When `include_non_vacuity=True` (default), emits companion `(push 1)` /
    `(check-sat)` / `(pop 1)` scope(s) verifying `sat` for assumptions and every
    extracted `SymImplies` antecedent (including conjunction-guarded nested
    implications) before the final refutation `(check-sat)` (which must return
    `unsat` for a valid lemma).
    """
    lemma_id = _validate_smt2_header_token("lemma_id", spec.lemma_id)
    spec_sha = _validate_smt2_header_token("spec_sha256", spec.spec_sha256)
    eff_merkle = _validate_smt2_header_token("merkle_sha256", merkle_sha256 or spec.spec_sha256)
    eff_constants = _validate_smt2_header_token(
        "reflected_constants_sha256",
        reflected_constants_sha256 or compute_reflected_constants_sha256(),
    )

    variables = collect_variables(*spec.assumptions, spec.obligation)
    domain_guards = domain_constraints_for_vars(variables)

    lines: list[str] = [
        f"; Lemma ID: {lemma_id}",
        f"; Tier: {spec.tier.value} | Domain: {spec.domain.value}",
        f"; Spec SHA-256: {spec_sha}",
        f"; Merkle SHA-256: {eff_merkle}",
        f"; Reflected Constants SHA-256: {eff_constants}",
    ]
    if catalog_merkle_root is not None:
        root_sha = _validate_smt2_header_token("catalog_merkle_root", catalog_merkle_root)
        lines.append(f"; Catalog Merkle Root: {root_sha}")

    lines.append("(set-logic QF_BV)")

    for name, var in variables.items():
        sym = format_smt2_identifier(name, quote=quote_identifiers)
        if isinstance(var, BoolVar):
            lines.append(f"(declare-const {sym} Bool)")
        else:
            lines.append(f"(declare-const {sym} (_ BitVec {var.bit_width}))")

    lines.extend(
        f"(assert {expr_to_smt2(guard, quote_identifiers=quote_identifiers)})"
        for guard in domain_guards
    )
    lines.extend(
        f"(assert {expr_to_smt2(assumption, quote_identifiers=quote_identifiers)})"
        for assumption in spec.assumptions
    )

    if include_non_vacuity:
        antecedents = extract_obligation_antecedents(spec.obligation)
        lines.append("; Companion non-vacuity checks - each scope expected sat")
        if antecedents:
            for ant in antecedents:
                lines.append("(push 1)")
                lines.append(f"(assert {expr_to_smt2(ant, quote_identifiers=quote_identifiers)})")
                lines.append("(check-sat)")
                lines.append("(pop 1)")
        else:
            lines.append("(push 1)")
            lines.append("(check-sat)")
            lines.append("(pop 1)")

    lines.append("; Refutation check - expected unsat when lemma is valid")
    oblig_smt = expr_to_smt2(spec.obligation, quote_identifiers=quote_identifiers)
    lines.append(f"(assert (not {oblig_smt}))")
    lines.append("(check-sat)")
    lines.append("(exit)")
    return "\n".join(lines) + "\n"


def export_catalog_smt2(
    dag: LemmaDAG,
    *,
    include_non_vacuity: bool = True,
    quote_identifiers: bool = False,
) -> dict[str, str]:
    """Export every lemma in topological order to `{lemma_id: smt2_script}`."""
    constants_sha = dag.reflected_constants_sha256
    root_sha = dag.catalog_merkle_root
    return {
        spec.lemma_id: export_lemma_smt2(
            spec,
            merkle_sha256=dag.merkle_hash_for(spec.lemma_id),
            reflected_constants_sha256=constants_sha,
            catalog_merkle_root=root_sha,
            include_non_vacuity=include_non_vacuity,
            quote_identifiers=quote_identifiers,
        )
        for spec in dag.topological_specs()
    }
