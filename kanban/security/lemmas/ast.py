"""Quantifier-free bitvector and small-model finite-set AST for security lemmas.

Provides immutable algebraic expressions over booleans, fixed-width unsigned
bitvectors, bounded enumerations, and canonical small-model finite entity sets
(U <= 8), along with length-prefixed SHA-256 framing and concrete evaluation.
"""

from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    "MAX_BITVEC_WIDTH",
    "MAX_UNIVERSE_SIZE",
    "SMTLIB2_RESERVED_IDENTIFIERS",
    "BitVecConst",
    "BitVecVar",
    "BoolConst",
    "BoolVar",
    "EntityVar",
    "EnumVar",
    "ExprSort",
    "FinSetVar",
    "SymAnd",
    "SymBitAnd",
    "SymBitNot",
    "SymBitOr",
    "SymEq",
    "SymExpr",
    "SymIff",
    "SymImplies",
    "SymInSet",
    "SymNot",
    "SymOr",
    "SymSubmask",
    "SymSubset",
    "SymUle",
    "SymUlt",
    "VariableDecl",
    "canonical_expr_bytes",
    "collect_variables",
    "domain_constraints_for_vars",
    "enum_const",
    "eval_expr",
    "finset_const",
    "length_prefixed_bytes",
    "length_prefixed_sha256",
    "sym_and",
    "sym_or",
]

MAX_BITVEC_WIDTH: Final[int] = 32
MAX_UNIVERSE_SIZE: Final[int] = 8

ExprSort = Literal["bool", "bv"]

_IDENTIFIER_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z][A-Za-z0-9_]{0,127}\Z")

SMTLIB2_RESERVED_IDENTIFIERS: Final[frozenset[str]] = frozenset(
    {
        # SMT-LIB v2.6 general reserved words
        "BINARY",
        "DECIMAL",
        "HEXADECIMAL",
        "NUMERAL",
        "STRING",
        "_",
        "as",
        "let",
        "exists",
        "forall",
        "match",
        "par",
        # SMT-LIB v2.6 command names (alphanumeric subset)
        "assert",
        "echo",
        "exit",
        "pop",
        "push",
        "reset",
        # SMT-LIB v2.6 Core & QF_BV sorts, constants, and operators
        "Array",
        "BitVec",
        "Bool",
        "Int",
        "Real",
        "RegLan",
        "String",
        "and",
        "bvadd",
        "bvand",
        "bvashr",
        "bvcomp",
        "bvlshr",
        "bvmul",
        "bvnand",
        "bvneg",
        "bvnor",
        "bvnot",
        "bvor",
        "bvsdiv",
        "bvsge",
        "bvsgt",
        "bvshl",
        "bvsle",
        "bvslt",
        "bvsmod",
        "bvsrem",
        "bvsub",
        "bvudiv",
        "bvuge",
        "bvugt",
        "bvule",
        "bvult",
        "bvurem",
        "bvxnor",
        "bvxor",
        "concat",
        "distinct",
        "extract",
        "false",
        "implies",
        "ite",
        "not",
        "or",
        "repeat",
        "rotate_left",
        "rotate_right",
        "sat",
        "sign_extend",
        "true",
        "unknown",
        "unsat",
        "xor",
        "zero_extend",
    }
)


def length_prefixed_bytes(*parts: bytes | str) -> bytes:
    """Encode variable-length byte/UTF-8 parts with big-endian uint32 length framing.

    Eliminates delimiter-shifting tuple collisions (GHSA-rgqv-mwc3-c78m class)
    across AST digests, Merkle trees, and policy constant reflections.
    """
    chunks: list[bytes] = []
    for part in parts:
        raw = part.encode("utf-8") if isinstance(part, str) else part
        chunks.append(struct.pack(">I", len(raw)))
        chunks.append(raw)
    return b"".join(chunks)


def length_prefixed_sha256(*parts: bytes | str) -> str:
    """Compute hex SHA-256 digest over length-prefixed parts."""
    return hashlib.sha256(length_prefixed_bytes(*parts)).hexdigest()


def _validate_identifier(name: str) -> None:
    raw_name: object = name
    if (
        not isinstance(raw_name, str)
        or _IDENTIFIER_RE.fullmatch(raw_name) is None
        or raw_name in SMTLIB2_RESERVED_IDENTIFIERS
    ):
        msg = f"Invalid symbolic variable identifier: {raw_name!r}"
        raise ValueError(msg)


def _validate_width(width: int, *, max_width: int = MAX_BITVEC_WIDTH) -> None:
    if isinstance(width, bool) or width < 1 or width > max_width:
        msg = f"Bitvector width must be in 1..{max_width}, got {width!r}"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class BoolVar:
    """Symbolic boolean variable."""

    name: str

    def __post_init__(self) -> None:
        """Validate variable identifier."""
        _validate_identifier(self.name)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width (0 for scalar booleans)."""
        return 0


@dataclass(frozen=True, slots=True)
class BoolConst:
    """Boolean literal constant."""

    value: bool

    def __post_init__(self) -> None:
        """Ensure strict bool value."""
        raw_val: object = self.value
        if not isinstance(raw_val, bool):
            msg = f"BoolConst requires bool, got {type(raw_val).__name__}"
            raise TypeError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width (0 for scalar booleans)."""
        return 0


@dataclass(frozen=True, slots=True)
class BitVecVar:
    """Symbolic unsigned fixed-width bitvector variable."""

    name: str
    width: int = 8

    def __post_init__(self) -> None:
        """Validate identifier and width bounds."""
        _validate_identifier(self.name)
        _validate_width(self.width)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bitvector width."""
        return self.width


@dataclass(frozen=True, slots=True)
class BitVecConst:
    """Unsigned fixed-width bitvector constant."""

    value: int
    width: int = 8

    def __post_init__(self) -> None:
        """Validate width and strictly bounds-check unsigned integer value (no silent masking)."""
        _validate_width(self.width)
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            msg = f"BitVecConst requires int, got {type(self.value).__name__}"
            raise TypeError(msg)
        mask = (1 << self.width) - 1
        if self.value < 0 or self.value > mask:
            msg = f"BitVecConst value {self.value} out of range 0..{mask} for width {self.width}"
            raise ValueError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bitvector width."""
        return self.width


@dataclass(frozen=True, slots=True)
class EnumVar:
    """Bounded finite-enumeration variable encoded as a domain-clamped bitvector."""

    name: str
    choices: tuple[str, ...]

    def __post_init__(self) -> None:
        """Validate identifier and non-empty distinct choices."""
        _validate_identifier(self.name)
        min_choices = 2
        if len(self.choices) < min_choices or len(set(self.choices)) != len(self.choices):
            msg = f"EnumVar {self.name!r} requires >= 2 distinct choices, got {self.choices!r}"
            raise ValueError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return minimal bit width representing all choices."""
        return max(1, (len(self.choices) - 1).bit_length())

    def index_of(self, choice: str) -> int:
        """Return integer index of a choice name."""
        if choice not in self.choices:
            msg = f"Unknown enum choice {choice!r} for {self.name!r} ({self.choices!r})"
            raise ValueError(msg)
        return self.choices.index(choice)


@dataclass(frozen=True, slots=True)
class EntityVar:
    """Small-model entity variable ranging over canonical atoms 0..universe-1."""

    name: str
    universe: int = 4

    def __post_init__(self) -> None:
        """Validate identifier and small-model universe bound."""
        _validate_identifier(self.name)
        min_u = 2
        if isinstance(self.universe, bool) or not (min_u <= self.universe <= MAX_UNIVERSE_SIZE):
            msg = f"EntityVar universe must be in 2..{MAX_UNIVERSE_SIZE}, got {self.universe!r}"
            raise ValueError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bit width needed to index 0..universe-1."""
        return max(1, (self.universe - 1).bit_length())


@dataclass(frozen=True, slots=True)
class FinSetVar:
    """Characteristic bitvector variable representing a subset of 0..universe-1."""

    name: str
    universe: int = 4

    def __post_init__(self) -> None:
        """Validate identifier and small-model universe bound."""
        _validate_identifier(self.name)
        min_u = 2
        if isinstance(self.universe, bool) or not (min_u <= self.universe <= MAX_UNIVERSE_SIZE):
            msg = f"FinSetVar universe must be in 2..{MAX_UNIVERSE_SIZE}, got {self.universe!r}"
            raise ValueError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return characteristic bitvector width equal to universe."""
        return self.universe


def enum_const(var: EnumVar, choice: str) -> BitVecConst:
    """Construct a typed BitVecConst matching an EnumVar choice label."""
    return BitVecConst(value=var.index_of(choice), width=var.bit_width)


def finset_const(elements: Iterable[int], *, universe: int = 4) -> BitVecConst:
    """Construct a characteristic BitVecConst from element indices in 0..universe-1."""
    _validate_width(universe, max_width=MAX_UNIVERSE_SIZE)
    mask = 0
    for idx in elements:
        if isinstance(idx, bool) or not isinstance(idx, int):
            msg = f"FinSet element index must be int, got {idx!r}"
            raise TypeError(msg)
        if idx < 0 or idx >= universe:
            msg = f"Element index {idx} outside universe 0..{universe - 1}"
            raise ValueError(msg)
        mask |= 1 << idx
    return BitVecConst(value=mask, width=universe)


def _require_bool(expr: SymExpr, ctx: str) -> None:
    if expr.sort != "bool":
        msg = f"{ctx} requires boolean expression, got sort={expr.sort!r} ({expr!r})"
        raise TypeError(msg)


def _require_matching_bv(left: SymExpr, right: SymExpr, ctx: str) -> int:
    if left.sort != "bv" or right.sort != "bv":
        msg = f"{ctx} requires bitvector operands, got {left.sort!r} and {right.sort!r}"
        raise TypeError(msg)
    if left.bit_width != right.bit_width:
        msg = f"{ctx} width mismatch: {left.bit_width} != {right.bit_width}"
        raise ValueError(msg)
    return left.bit_width


@dataclass(frozen=True, slots=True)
class SymNot:
    """Logical negation of a boolean expression."""

    operand: SymExpr

    def __post_init__(self) -> None:
        """Ensure operand is boolean."""
        _require_bool(self.operand, "SymNot")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymAnd:
    """Logical conjunction over one or more boolean expressions."""

    operands: tuple[SymExpr, ...]

    def __post_init__(self) -> None:
        """Ensure non-empty boolean operands."""
        if not self.operands:
            msg = "SymAnd requires at least one operand"
            raise ValueError(msg)
        for op in self.operands:
            _require_bool(op, "SymAnd")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymOr:
    """Logical disjunction over one or more boolean expressions."""

    operands: tuple[SymExpr, ...]

    def __post_init__(self) -> None:
        """Ensure non-empty boolean operands."""
        if not self.operands:
            msg = "SymOr requires at least one operand"
            raise ValueError(msg)
        for op in self.operands:
            _require_bool(op, "SymOr")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymImplies:
    """Logical implication (antecedent => consequent)."""

    antecedent: SymExpr
    consequent: SymExpr

    def __post_init__(self) -> None:
        """Ensure boolean operands."""
        _require_bool(self.antecedent, "SymImplies.antecedent")
        _require_bool(self.consequent, "SymImplies.consequent")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymIff:
    """Logical bi-implication (left <=> right)."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Ensure boolean operands."""
        _require_bool(self.left, "SymIff.left")
        _require_bool(self.right, "SymIff.right")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymEq:
    """Equality comparison across matching-sort and matching-width expressions."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Ensure operands share sort and bit width."""
        if self.left.sort != self.right.sort or self.left.bit_width != self.right.bit_width:
            msg = (
                f"SymEq sort/width mismatch: ({self.left.sort}, {self.left.bit_width}) "
                f"vs ({self.right.sort}, {self.right.bit_width})"
            )
            raise TypeError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymBitAnd:
    """Bitwise AND / finite-set intersection across matching-width bitvectors."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Validate matching bitvector operands."""
        _require_matching_bv(self.left, self.right, "SymBitAnd")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bitvector width."""
        return self.left.bit_width


@dataclass(frozen=True, slots=True)
class SymBitOr:
    """Bitwise OR / finite-set union across matching-width bitvectors."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Validate matching bitvector operands."""
        _require_matching_bv(self.left, self.right, "SymBitOr")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bitvector width."""
        return self.left.bit_width


@dataclass(frozen=True, slots=True)
class SymBitNot:
    """Bitwise complement across a fixed-width bitvector."""

    operand: SymExpr

    def __post_init__(self) -> None:
        """Ensure operand is a bitvector."""
        if self.operand.sort != "bv":
            msg = f"SymBitNot requires bitvector operand, got {self.operand.sort!r}"
            raise TypeError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bv"

    @property
    def bit_width(self) -> int:
        """Return bitvector width."""
        return self.operand.bit_width


@dataclass(frozen=True, slots=True)
class SymSubmask:
    """Bitmask inclusion predicate: (sub & ~sup) == 0."""

    sub: SymExpr
    sup: SymExpr

    def __post_init__(self) -> None:
        """Validate matching bitvector operands."""
        _require_matching_bv(self.sub, self.sup, "SymSubmask")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymSubset:
    """Finite-set subset predicate over characteristic bitvectors: sub <= sup."""

    subset_expr: SymExpr
    superset_expr: SymExpr

    def __post_init__(self) -> None:
        """Validate matching finite-set bitvector operands."""
        _require_matching_bv(self.subset_expr, self.superset_expr, "SymSubset")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymUlt:
    """Unsigned strict less-than predicate (left < right)."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Validate matching bitvector operands."""
        _require_matching_bv(self.left, self.right, "SymUlt")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymUle:
    """Unsigned less-than-or-equal predicate (left <= right)."""

    left: SymExpr
    right: SymExpr

    def __post_init__(self) -> None:
        """Validate matching bitvector operands."""
        _require_matching_bv(self.left, self.right, "SymUle")

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


@dataclass(frozen=True, slots=True)
class SymInSet:
    """Finite-set membership predicate: element in finset."""

    element: SymExpr
    finset: SymExpr

    def __post_init__(self) -> None:
        """Validate element index bitvector against characteristic set width."""
        if self.element.sort != "bv" or self.finset.sort != "bv":
            msg = "SymInSet requires bitvector element and characteristic finset"
            raise TypeError(msg)
        universe = self.finset.bit_width
        expected_el_width = max(1, (universe - 1).bit_length())
        if universe > MAX_UNIVERSE_SIZE or self.element.bit_width != expected_el_width:
            msg = (
                f"SymInSet width mismatch: element width {self.element.bit_width} "
                f"incompatible with finset universe {universe} (expected {expected_el_width})"
            )
            raise ValueError(msg)

    @property
    def sort(self) -> ExprSort:
        """Return expression sort."""
        return "bool"

    @property
    def bit_width(self) -> int:
        """Return bit width."""
        return 0


VariableDecl = BoolVar | BitVecVar | EnumVar | EntityVar | FinSetVar

SymExpr = (
    BoolVar
    | BoolConst
    | BitVecVar
    | BitVecConst
    | EnumVar
    | EntityVar
    | FinSetVar
    | SymNot
    | SymAnd
    | SymOr
    | SymImplies
    | SymIff
    | SymEq
    | SymBitAnd
    | SymBitOr
    | SymBitNot
    | SymSubmask
    | SymSubset
    | SymUlt
    | SymUle
    | SymInSet
)


def sym_and(*operands: SymExpr) -> SymExpr:
    """Construct a conjunction over boolean expressions (BoolConst(True) if empty)."""
    if not operands:
        return BoolConst(value=True)
    if len(operands) == 1:
        _require_bool(operands[0], "sym_and")
        return operands[0]
    return SymAnd(operands=tuple(operands))


def sym_or(*operands: SymExpr) -> SymExpr:
    """Construct a disjunction over boolean expressions (BoolConst(False) if empty)."""
    if not operands:
        return BoolConst(value=False)
    if len(operands) == 1:
        _require_bool(operands[0], "sym_or")
        return operands[0]
    return SymOr(operands=tuple(operands))


def canonical_expr_bytes(expr: SymExpr) -> bytes:  # noqa: C901, PLR0911, PLR0912
    """Serialize a SymExpr into canonical length-prefixed bytes for SHA-256 hashing."""
    match expr:
        case BoolVar(name=name):
            return length_prefixed_bytes("BoolVar", name)
        case BoolConst(value=val):
            return length_prefixed_bytes("BoolConst", "1" if val else "0")
        case BitVecVar(name=name, width=width):
            return length_prefixed_bytes("BitVecVar", name, str(width))
        case BitVecConst(value=val, width=width):
            return length_prefixed_bytes("BitVecConst", str(val), str(width))
        case EnumVar(name=name, choices=choices):
            return length_prefixed_bytes("EnumVar", name, *choices)
        case EntityVar(name=name, universe=universe):
            return length_prefixed_bytes("EntityVar", name, str(universe))
        case FinSetVar(name=name, universe=universe):
            return length_prefixed_bytes("FinSetVar", name, str(universe))
        case SymNot(operand=op):
            return length_prefixed_bytes("SymNot", canonical_expr_bytes(op))
        case SymAnd(operands=ops):
            return length_prefixed_bytes("SymAnd", *(canonical_expr_bytes(o) for o in ops))
        case SymOr(operands=ops):
            return length_prefixed_bytes("SymOr", *(canonical_expr_bytes(o) for o in ops))
        case SymImplies(antecedent=ant, consequent=cons):
            return length_prefixed_bytes(
                "SymImplies", canonical_expr_bytes(ant), canonical_expr_bytes(cons)
            )
        case SymIff(left=left, right=right):
            return length_prefixed_bytes(
                "SymIff", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymEq(left=left, right=right):
            return length_prefixed_bytes(
                "SymEq", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymBitAnd(left=left, right=right):
            return length_prefixed_bytes(
                "SymBitAnd", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymBitOr(left=left, right=right):
            return length_prefixed_bytes(
                "SymBitOr", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymBitNot(operand=op):
            return length_prefixed_bytes("SymBitNot", canonical_expr_bytes(op))
        case SymSubmask(sub=sub, sup=sup):
            return length_prefixed_bytes(
                "SymSubmask", canonical_expr_bytes(sub), canonical_expr_bytes(sup)
            )
        case SymSubset(subset_expr=sub, superset_expr=sup):
            return length_prefixed_bytes(
                "SymSubset", canonical_expr_bytes(sub), canonical_expr_bytes(sup)
            )
        case SymUlt(left=left, right=right):
            return length_prefixed_bytes(
                "SymUlt", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymUle(left=left, right=right):
            return length_prefixed_bytes(
                "SymUle", canonical_expr_bytes(left), canonical_expr_bytes(right)
            )
        case SymInSet(element=el, finset=fs):
            return length_prefixed_bytes(
                "SymInSet", canonical_expr_bytes(el), canonical_expr_bytes(fs)
            )


def _expr_children(node: SymExpr) -> tuple[SymExpr, ...]:
    """Return immediate child expressions of a SymExpr node."""
    children: tuple[SymExpr, ...]
    match node:
        case (
            BoolVar()
            | BitVecVar()
            | EnumVar()
            | EntityVar()
            | FinSetVar()
            | BoolConst()
            | BitVecConst()
        ):
            children = ()
        case SymNot(operand=op) | SymBitNot(operand=op):
            children = (op,)
        case SymAnd(operands=ops) | SymOr(operands=ops):
            children = ops
        case SymImplies(antecedent=a, consequent=b):
            children = (a, b)
        case (
            SymIff(left=a, right=b)
            | SymEq(left=a, right=b)
            | SymBitAnd(left=a, right=b)
            | SymBitOr(left=a, right=b)
            | SymUlt(left=a, right=b)
            | SymUle(left=a, right=b)
        ):
            children = (a, b)
        case SymSubmask(sub=a, sup=b) | SymSubset(subset_expr=a, superset_expr=b):
            children = (a, b)
        case SymInSet(element=a, finset=b):
            children = (a, b)
    return children


def collect_variables(*exprs: SymExpr) -> dict[str, VariableDecl]:
    """Collect all symbolic variable declarations sorted deterministically by name.

    Raises ValueError if the same variable name is declared with conflicting types.
    """
    found: dict[str, VariableDecl] = {}
    worklist = list(exprs)
    while worklist:
        node = worklist.pop()
        if isinstance(node, (BoolVar, BitVecVar, EnumVar, EntityVar, FinSetVar)):
            existing = found.get(node.name)
            if existing is not None and existing != node:
                msg = f"Conflicting variable declarations for {node.name!r}: {existing} vs {node}"
                raise ValueError(msg)
            found[node.name] = node
        else:
            worklist.extend(_expr_children(node))
    return dict(sorted(found.items()))


def domain_constraints_for_vars(variables: Mapping[str, VariableDecl]) -> list[SymExpr]:
    """Build implicit cardinality bounds for EnumVar and EntityVar declarations.

    When len(choices) or universe is not a power of two (e.g., 3 choices in 2 bits),
    clamping val < cardinality prevents unreachable bit codes from appearing as
    spurious counterexamples.
    """
    guards: list[SymExpr] = []
    for var in variables.values():
        if isinstance(var, EnumVar):
            cap = 1 << var.bit_width
            if len(var.choices) < cap:
                guards.append(SymUlt(var, BitVecConst(len(var.choices), width=var.bit_width)))
        elif isinstance(var, EntityVar):
            cap = 1 << var.bit_width
            if var.universe < cap:
                guards.append(SymUlt(var, BitVecConst(var.universe, width=var.bit_width)))
    return guards


def _resolve_int_in_bounds(raw: object, *, name: str, upper_inclusive: int) -> int:
    """Validate that raw is a strict non-boolean integer within 0..upper_inclusive."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        msg = f"Expected integer/decoded value for {name!r}, got {raw!r}"
        raise TypeError(msg)
    if raw < 0 or raw > upper_inclusive:
        msg = f"Value {raw} out of range 0..{upper_inclusive} for {name!r}"
        raise ValueError(msg)
    return raw


def _resolve_entity_value(var: EntityVar, raw: object) -> int:
    """Resolve an EntityVar assignment ('e0'..'e{U-1}' or int in 0..U-1) with strict bounds."""
    if isinstance(raw, str):
        suffix = raw[1:] if raw.startswith("e") else ""
        if (
            not suffix
            or not suffix.isascii()
            or not suffix.isdigit()
            or (len(suffix) > 1 and suffix.startswith("0"))
        ):
            msg = f"Invalid EntityVar atom {raw!r} for {var.name!r} (universe={var.universe})"
            raise ValueError(msg)
        idx = int(suffix)
        if idx < 0 or idx >= var.universe:
            msg = f"EntityVar atom {raw!r} out of range 0..{var.universe - 1} for {var.name!r}"
            raise ValueError(msg)
        return idx
    return _resolve_int_in_bounds(raw, name=var.name, upper_inclusive=var.universe - 1)


def _resolve_finset_value(var: FinSetVar, raw: object) -> int:
    """Resolve a FinSetVar assignment (tuple/set/frozenset of indices or mask) strictly."""
    if isinstance(raw, (tuple, frozenset, set)):
        mask = 0
        for idx in raw:
            if isinstance(idx, bool) or not isinstance(idx, int):
                msg = f"FinSetVar {var.name!r} element must be int, got {idx!r}"
                raise TypeError(msg)
            if idx < 0 or idx >= var.universe:
                msg = f"FinSetVar {var.name!r} element {idx} out of range 0..{var.universe - 1}"
                raise ValueError(msg)
            mask |= 1 << idx
        return mask
    return _resolve_int_in_bounds(raw, name=var.name, upper_inclusive=(1 << var.bit_width) - 1)


def _resolve_bv_value(
    var: BitVecVar | EnumVar | EntityVar | FinSetVar,
    raw: object,
) -> int:
    """Resolve an assignment dictionary entry into its unsigned integer bit-pattern."""
    if isinstance(var, EnumVar):
        if isinstance(raw, str):
            return var.index_of(raw)
        return _resolve_int_in_bounds(raw, name=var.name, upper_inclusive=len(var.choices) - 1)
    if isinstance(var, EntityVar):
        return _resolve_entity_value(var, raw)
    if isinstance(var, FinSetVar):
        return _resolve_finset_value(var, raw)
    return _resolve_int_in_bounds(raw, name=var.name, upper_inclusive=(1 << var.bit_width) - 1)


def eval_expr(  # noqa: C901, PLR0911, PLR0912
    expr: SymExpr,
    env: Mapping[str, int | bool | str | tuple[int, ...] | frozenset[int]],
) -> bool | int:
    """Evaluate a SymExpr concretely under a variable assignment mapping."""
    match expr:
        case BoolConst(value=val):
            return val
        case BitVecConst(value=val):
            return val
        case BoolVar(name=name):
            raw = env[name]
            if not isinstance(raw, bool):
                msg = f"Expected bool for {name!r}, got {raw!r}"
                raise TypeError(msg)
            return raw
        case BitVecVar() | EnumVar() | EntityVar() | FinSetVar():
            return _resolve_bv_value(expr, env[expr.name])
        case SymNot(operand=op):
            return not bool(eval_expr(op, env))
        case SymAnd(operands=ops):
            return all(bool(eval_expr(o, env)) for o in ops)
        case SymOr(operands=ops):
            return any(bool(eval_expr(o, env)) for o in ops)
        case SymImplies(antecedent=ant, consequent=cons):
            return (not bool(eval_expr(ant, env))) or bool(eval_expr(cons, env))
        case SymIff(left=left, right=right):
            return bool(eval_expr(left, env)) == bool(eval_expr(right, env))
        case SymEq(left=left, right=right):
            return eval_expr(left, env) == eval_expr(right, env)
        case SymBitAnd(left=left, right=right):
            return int(eval_expr(left, env)) & int(eval_expr(right, env))
        case SymBitOr(left=left, right=right):
            return int(eval_expr(left, env)) | int(eval_expr(right, env))
        case SymBitNot(operand=op):
            mask = (1 << op.bit_width) - 1
            return (~int(eval_expr(op, env))) & mask
        case SymSubmask(sub=sub, sup=sup) | SymSubset(subset_expr=sub, superset_expr=sup):
            return (int(eval_expr(sub, env)) & (~int(eval_expr(sup, env)))) == 0
        case SymUlt(left=left, right=right):
            return int(eval_expr(left, env)) < int(eval_expr(right, env))
        case SymUle(left=left, right=right):
            return int(eval_expr(left, env)) <= int(eval_expr(right, env))
        case SymInSet(element=el, finset=fs):
            idx = int(eval_expr(el, env))
            set_mask = int(eval_expr(fs, env))
            return bool((set_mask >> idx) & 1)
