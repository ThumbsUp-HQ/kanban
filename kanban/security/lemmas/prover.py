"""Zero-dependency interleaved-bit ROBDD prover for QF_BV security lemmas.

Implements canonical Reduced Ordered Binary Decision Diagrams (ROBDD) with:
- Interleaved bit-slice variable ordering for sub-millisecond bitvector proofs,
- Mandatory non-vacuity checks (SAT(Assumptions)) preventing False => Anything,
- Independent concrete-evaluator cross-verification of witnesses/counterexamples,
- Dafny-style measure-complexity seed-permutation stability verification, and
- Mandatory mutation-kill canary enforcement.
"""

from __future__ import annotations

import hashlib
import hmac
import random
import statistics
import time
from typing import TYPE_CHECKING, Final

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
    VariableDecl,
    collect_variables,
    domain_constraints_for_vars,
    eval_expr,
    sym_and,
)
from kanban.security.lemmas.types import (
    AssignmentValue,
    ComplexityMetrics,
    CounterexampleModel,
    LemmaProofResult,
    LemmaSpec,
    ProofVerdict,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "DEFAULT_COMPLEXITY_CV_CEILING",
    "DEFAULT_PERMUTATIONS",
    "GLOBAL_MAX_BDD_NODES",
    "MAX_BDD_NODES_PER_LEMMA",
    "MIN_NODES_FOR_CV_GATE",
    "FiniteDomainProver",
    "LemmaVerificationInternalError",
    "MutationCanarySurvivedError",
    "extract_obligation_antecedents",
]

MAX_BDD_NODES_PER_LEMMA: Final[int] = 16_384
GLOBAL_MAX_BDD_NODES: Final[int] = 65_536
DEFAULT_PERMUTATIONS: Final[int] = 8
DEFAULT_COMPLEXITY_CV_CEILING: Final[float] = 0.15
MIN_NODES_FOR_CV_GATE: Final[int] = 32
_FIRST_VAR_NODE: Final[int] = 2
_TERMINAL_SENTINEL_LEVEL: Final[int] = 1_000_000_000


class _ComplexityBudgetExceededError(Exception):
    """Internal signal raised when ROBDD node allocation exceeds configured cap."""


class MutationCanarySurvivedError(RuntimeError):
    """Raised when a registered defective mutation canary fails to produce COUNTEREXAMPLE."""


class LemmaVerificationInternalError(RuntimeError):
    """Raised if an extracted ROBDD model disagrees with independent concrete evaluation."""


class _RobddArena:
    """Hash-consed Reduced Ordered Binary Decision Diagram arena."""

    __slots__ = ("_and_memo", "_iff_memo", "_max_nodes", "_nodes", "_not_memo", "_unique")

    def __init__(self, *, max_nodes: int = MAX_BDD_NODES_PER_LEMMA) -> None:
        self._max_nodes = min(max_nodes, GLOBAL_MAX_BDD_NODES)
        # Terminal 0 = FALSE, Terminal 1 = TRUE (sentinel level > all variable levels)
        self._nodes: list[tuple[int, int, int]] = [
            (_TERMINAL_SENTINEL_LEVEL, 0, 0),
            (_TERMINAL_SENTINEL_LEVEL, 1, 1),
        ]
        self._unique: dict[int, int] = {}
        self._and_memo: dict[int, int] = {}
        self._iff_memo: dict[int, int] = {}
        self._not_memo: dict[int, int] = {0: 1, 1: 0}

    @property
    def node_count(self) -> int:
        """Return total allocated ROBDD nodes (including 2 terminals)."""
        return len(self._nodes)

    def reachable_node_count(self, *roots: int) -> int:
        """Return canonical live ROBDD node count reachable from given roots (plus 2 terminals)."""
        visited: set[int] = set()
        stack = [r for r in roots if r >= _FIRST_VAR_NODE]
        nodes = self._nodes
        while stack:
            nid = stack.pop()
            if nid in visited:
                continue
            visited.add(nid)
            _, low, high = nodes[nid]
            if low >= _FIRST_VAR_NODE and low not in visited:
                stack.append(low)
            if high >= _FIRST_VAR_NODE and high not in visited:
                stack.append(high)
        return len(visited) + _FIRST_VAR_NODE

    def mk_node(self, level: int, low: int, high: int) -> int:
        """Create or lookup a canonical reduced ROBDD node."""
        if low == high:
            return low
        ukey = (level << 32) | (low << 16) | high
        existing = self._unique.get(ukey)
        if existing is not None:
            return existing
        if len(self._nodes) >= self._max_nodes:
            raise _ComplexityBudgetExceededError
        node_id = len(self._nodes)
        self._nodes.append((level, low, high))
        self._unique[ukey] = node_id
        return node_id

    def var_node(self, level: int) -> int:
        """Return ROBDD node testing variable at given level."""
        return self.mk_node(level, 0, 1)

    def bdd_not(self, a: int) -> int:
        """Negate ROBDD node with per-node memoization."""
        cached = self._not_memo.get(a)
        if cached is not None:
            return cached
        level, low, high = self._nodes[a]
        nl = self.bdd_not(low)
        nh = self.bdd_not(high)
        res = self.mk_node(level, nl, nh)
        self._not_memo[a] = res
        self._not_memo[res] = a
        return res

    def bdd_and(self, a: int, b: int) -> int:  # noqa: C901, PLR0912
        """Conjoin two ROBDD nodes with commutative integer-key memoization."""
        if a == 0 or b == 0:
            return 0
        if a == 1:
            return b
        if b in (1, a):
            return a
        if a > b:
            a, b = b, a
        mkey = (a << 16) | b
        memo = self._and_memo
        cached = memo.get(mkey)
        if cached is not None:
            return cached

        nodes = self._nodes
        an = nodes[a]
        bn = nodes[b]
        al = an[0]
        bl = bn[0]
        if al == bl:
            top = al
            rl = self.bdd_and(an[1], bn[1])
            rh = self.bdd_and(an[2], bn[2])
        elif al < bl:
            top = al
            rl = self.bdd_and(an[1], b)
            rh = self.bdd_and(an[2], b)
        else:
            top = bl
            rl = self.bdd_and(a, bn[1])
            rh = self.bdd_and(a, bn[2])

        if rl == rh:
            res = rl
        else:
            ukey = (top << 32) | (rl << 16) | rh
            unique = self._unique
            existing = unique.get(ukey)
            if existing is not None:
                res = existing
            else:
                if len(nodes) >= self._max_nodes:
                    raise _ComplexityBudgetExceededError
                res = len(nodes)
                nodes.append((top, rl, rh))
                unique[ukey] = res
        memo[mkey] = res
        return res

    def bdd_or(self, a: int, b: int) -> int:
        """Disjoin two ROBDD nodes via De Morgan over cached bdd_not/bdd_and."""
        if a == 1 or b == 1:
            return 1
        if a == 0:
            return b
        if b in (0, a):
            return a
        return self.bdd_not(self.bdd_and(self.bdd_not(a), self.bdd_not(b)))

    def bdd_implies(self, a: int, b: int) -> int:
        """Implication (a => b) of two ROBDD nodes."""
        if a == 0 or b in (1, a):
            return 1
        if a == 1:
            return b
        return self.bdd_not(self.bdd_and(a, self.bdd_not(b)))

    def bdd_iff(self, a: int, b: int) -> int:  # noqa: PLR0911
        """Bi-implication of two ROBDD nodes with commutative memoization."""
        if a == b:
            return 1
        if a == 1:
            return b
        if b == 1:
            return a
        if a == 0:
            return self.bdd_not(b)
        if b == 0:
            return self.bdd_not(a)
        if a > b:
            a, b = b, a
        mkey = (a << 16) | b
        memo = self._iff_memo
        cached = memo.get(mkey)
        if cached is not None:
            return cached

        nodes = self._nodes
        an = nodes[a]
        bn = nodes[b]
        al = an[0]
        bl = bn[0]
        if al == bl:
            top = al
            rl = self.bdd_iff(an[1], bn[1])
            rh = self.bdd_iff(an[2], bn[2])
        elif al < bl:
            top = al
            rl = self.bdd_iff(an[1], b)
            rh = self.bdd_iff(an[2], b)
        else:
            top = bl
            rl = self.bdd_iff(a, bn[1])
            rh = self.bdd_iff(a, bn[2])

        res = self.mk_node(top, rl, rh)
        memo[mkey] = res
        return res

    def extract_sat_bits(self, root: int) -> dict[int, bool]:
        """Extract one deterministic satisfying path from root to terminal 1."""
        if root == 0:
            msg = "Cannot extract satisfying assignment from UNSAT terminal 0"
            raise ValueError(msg)
        assignment: dict[int, bool] = {}
        curr = root
        while curr >= _FIRST_VAR_NODE:
            level, low, high = self._nodes[curr]
            if low != 0:
                assignment[level] = False
                curr = low
            else:
                assignment[level] = True
                curr = high
        return assignment


_BvDecl = BitVecVar | EnumVar | EntityVar | FinSetVar


class _DisjointSet:
    """Deterministic path-compressing Union-Find over variable names."""

    __slots__ = ("_parent",)

    def __init__(self, names: Mapping[str, object]) -> None:
        self._parent = {name: name for name in names}

    def find(self, name: str) -> str:
        """Find canonical representative with path compression."""
        parent = self._parent
        root = name
        while parent[root] != root:
            root = parent[root]
        curr = name
        while parent[curr] != root:
            nxt = parent[curr]
            parent[curr] = root
            curr = nxt
        return root

    def union(self, a: str, b: str) -> None:
        """Merge two sets deterministically using lexicographic root."""
        ra, rb = self.find(a), self.find(b)
        if ra < rb:
            self._parent[rb] = ra
        elif rb < ra:
            self._parent[ra] = rb


def _is_boolean_connective(node: SymExpr) -> bool:
    """Return True if node is a logical connective rather than a bitvector atom."""
    if isinstance(node, (SymNot, SymAnd, SymOr, SymImplies, SymIff)):
        return True
    return isinstance(node, SymEq) and node.left.sort == "bool"


def _connective_operands(node: SymExpr) -> Sequence[SymExpr]:
    """Return immediate child formulas of a boolean connective node."""
    if isinstance(node, SymNot):
        return (node.operand,)
    if isinstance(node, (SymAnd, SymOr)):
        return node.operands
    if isinstance(node, SymImplies):
        return (node.antecedent, node.consequent)
    if isinstance(node, (SymIff, SymEq)):
        return (node.left, node.right)
    return ()


def _group_bv_components(
    bv_by_name: Mapping[str, _BvDecl],
    exprs: Sequence[SymExpr],
) -> list[list[_BvDecl]]:
    """Group bitvector variables that co-occur in atomic predicates via Union-Find."""
    dsu = _DisjointSet(bv_by_name)
    worklist = list(exprs)
    while worklist:
        node = worklist.pop()
        if _is_boolean_connective(node):
            worklist.extend(_connective_operands(node))
        else:
            atom_bv = [n for n in collect_variables(node) if n in bv_by_name]
            for other in atom_bv[1:]:
                dsu.union(atom_bv[0], other)

    grouped: dict[str, list[_BvDecl]] = {}
    for name, var in bv_by_name.items():
        grouped.setdefault(dsu.find(name), []).append(var)
    return [grouped[root] for root in sorted(grouped)]


def _partition_bool_names(
    bool_vars: Sequence[BoolVar],
    exprs: Sequence[SymExpr],
) -> tuple[list[str], list[str], list[str]]:
    """Partition BoolVars into antecedent triggers, free inputs, and SymIff-defined outputs."""
    defined: set[str] = set()
    triggers: set[str] = set()
    for expr in exprs:
        if isinstance(expr, SymIff):
            if isinstance(expr.left, BoolVar) and not isinstance(expr.right, BoolVar):
                defined.add(expr.left.name)
            elif isinstance(expr.right, BoolVar) and not isinstance(expr.left, BoolVar):
                defined.add(expr.right.name)
        elif (
            isinstance(expr, SymImplies)
            and isinstance(expr.antecedent, BoolVar)
            and not isinstance(expr.consequent, BoolVar)
        ):
            triggers.add(expr.antecedent.name)
    triggers -= defined
    trigger_list = [v.name for v in bool_vars if v.name in triggers]
    input_list = [v.name for v in bool_vars if v.name not in defined and v.name not in triggers]
    output_list = [v.name for v in bool_vars if v.name in defined]
    return trigger_list, input_list, output_list


def _order_components_by_width(
    raw_components: Sequence[list[_BvDecl]],
    rng: random.Random | None,
) -> list[list[_BvDecl]]:
    """Order bitvector components by descending bit-width, shuffling equal-width ties."""
    width_buckets: dict[int, list[list[_BvDecl]]] = {}
    for comp in raw_components:
        total_bits = sum(v.bit_width for v in comp)
        width_buckets.setdefault(total_bits, []).append(comp)

    ordered: list[list[_BvDecl]] = []
    for total_bits in sorted(width_buckets, reverse=True):
        bucket = width_buckets[total_bits]
        if rng is not None:
            rng.shuffle(bucket)
        ordered.extend(bucket)
    return ordered


def _collect_defined_bv_names(exprs: Sequence[SymExpr]) -> set[str]:
    """Identify bitvector variables functionally defined via SymEq(var, compound_expr)."""
    defined: set[str] = set()
    worklist = list(exprs)
    while worklist:
        node = worklist.pop()
        if isinstance(node, SymAnd):
            worklist.extend(node.operands)
        elif isinstance(node, SymImplies):
            worklist.append(node.consequent)
        elif isinstance(node, SymEq) and node.left.sort == "bv":
            if isinstance(node.left, (BitVecVar, EnumVar, EntityVar, FinSetVar)) and not isinstance(
                node.right, (BitVecVar, EnumVar, EntityVar, FinSetVar, BitVecConst)
            ):
                defined.add(node.left.name)
            elif isinstance(
                node.right, (BitVecVar, EnumVar, EntityVar, FinSetVar)
            ) and not isinstance(
                node.left, (BitVecVar, EnumVar, EntityVar, FinSetVar, BitVecConst)
            ):
                defined.add(node.right.name)
    return defined


def _interleave_component_bits(
    comp: Sequence[_BvDecl],
    rng: random.Random | None,
    defined_bv_names: set[str],
) -> list[tuple[str, int]]:
    """Interleave LSB-to-MSB bit slices within a single connected bitvector component."""
    in_non_finset = sorted(
        (v for v in comp if not isinstance(v, FinSetVar) and v.name not in defined_bv_names),
        key=lambda v: (v.bit_width, v.name),
    )
    out_non_finset = sorted(
        (v for v in comp if not isinstance(v, FinSetVar) and v.name in defined_bv_names),
        key=lambda v: (v.bit_width, v.name),
    )
    in_finset = sorted(
        (v for v in comp if isinstance(v, FinSetVar) and v.name not in defined_bv_names),
        key=lambda v: (v.bit_width, v.name),
    )
    out_finset = sorted(
        (v for v in comp if isinstance(v, FinSetVar) and v.name in defined_bv_names),
        key=lambda v: (v.bit_width, v.name),
    )
    if rng is not None:
        rng.shuffle(in_non_finset)
        rng.shuffle(out_non_finset)
        rng.shuffle(in_finset)
        rng.shuffle(out_finset)
    comp_ordered = [*in_non_finset, *out_non_finset, *in_finset, *out_finset]
    comp_width = max(v.bit_width for v in comp_ordered)
    pairs: list[tuple[str, int]] = []
    for bit_idx in range(comp_width):
        pairs.extend((v.name, bit_idx) for v in comp_ordered if bit_idx < v.bit_width)
    return pairs


class _OrderPartition:
    """Precomputed structural variable partition shared across all K permutations of a lemma."""

    __slots__ = (
        "defined_bv_names",
        "input_bools",
        "output_bools",
        "raw_components",
        "trigger_bools",
    )

    def __init__(
        self,
        variables: Mapping[str, VariableDecl],
        exprs: Sequence[SymExpr],
    ) -> None:
        bv_by_name: dict[str, _BvDecl] = {}
        bool_vars: list[BoolVar] = []
        for name, var in variables.items():
            if isinstance(var, BoolVar):
                bool_vars.append(var)
            else:
                bv_by_name[name] = var
        self.raw_components = _group_bv_components(bv_by_name, exprs) if bv_by_name else []
        self.defined_bv_names = _collect_defined_bv_names(exprs) if bv_by_name else set()
        self.trigger_bools, self.input_bools, self.output_bools = _partition_bool_names(
            bool_vars, exprs
        )


def _build_interleaved_order(
    variables: Mapping[str, VariableDecl],
    *,
    exprs: Sequence[SymExpr] = (),
    seed_bytes: bytes | None = None,
    custom_bit_order: Sequence[tuple[str, int]] | None = None,
    partition: _OrderPartition | None = None,
) -> dict[tuple[str, int], int]:
    """Assign ROBDD variable levels using component-local bit-slice interleaving.

    Connected bitvector variables (co-occurring in atomic relations) are interleaved
    together LSB-to-MSB so unrelated predicates never cross-cut bit slices. When
    seed_bytes is provided, deterministically permutes component order, intra-component
    variable precedence, and boolean group order (Dafny measure-complexity pattern).
    """
    if custom_bit_order is not None:
        return {pair: idx for idx, pair in enumerate(custom_bit_order)}

    part = partition if partition is not None else _OrderPartition(variables, exprs)

    rng: random.Random | None = None
    if seed_bytes is not None:
        seed_int = int.from_bytes(seed_bytes[:8], "big")
        rng = random.Random(seed_int)  # noqa: S311

    components = _order_components_by_width(part.raw_components, rng)

    ordered_pairs: list[tuple[str, int]] = []
    for comp in components:
        ordered_pairs.extend(_interleave_component_bits(comp, rng, part.defined_bv_names))

    trigger_bools = list(part.trigger_bools)
    input_bools = list(part.input_bools)
    output_bools = list(part.output_bools)
    if rng is not None:
        rng.shuffle(trigger_bools)
        rng.shuffle(input_bools)
        rng.shuffle(output_bools)
    ordered_pairs.extend((name, 0) for name in trigger_bools)
    ordered_pairs.extend((name, 0) for name in input_bools)
    ordered_pairs.extend((name, 0) for name in output_bools)

    return {pair: level for level, pair in enumerate(ordered_pairs)}


class _BitBlaster:
    """Compiles SymExpr trees into ROBDD boolean and bitvector nodes with DAG memoization."""

    __slots__ = ("_arena", "_bool_cache", "_bv_cache", "_level_map", "_vars")

    def __init__(
        self,
        arena: _RobddArena,
        variables: Mapping[str, VariableDecl],
        level_map: Mapping[tuple[str, int], int],
    ) -> None:
        self._arena = arena
        self._vars = variables
        self._level_map = level_map
        self._bool_cache: dict[SymExpr, int] = {}
        self._bv_cache: dict[SymExpr, tuple[int, ...]] = {}

    def compile_bool(self, expr: SymExpr) -> int:
        """Compile a boolean SymExpr into a single ROBDD node ID (memoized)."""
        cached = self._bool_cache.get(expr)
        if cached is not None:
            return cached
        res = self._compile_bool_uncached(expr)
        self._bool_cache[expr] = res
        return res

    def _compile_bool_uncached(self, expr: SymExpr) -> int:  # noqa: C901, PLR0911, PLR0912
        """Compile a boolean SymExpr into a single ROBDD node ID."""
        arena = self._arena
        match expr:
            case BoolConst(value=val):
                return 1 if val else 0
            case BoolVar(name=name):
                return arena.var_node(self._level_map[(name, 0)])
            case SymNot(operand=op):
                return arena.bdd_not(self.compile_bool(op))
            case SymAnd(operands=ops):
                acc = 1
                for item in ops:
                    acc = arena.bdd_and(acc, self.compile_bool(item))
                    if acc == 0:
                        break
                return acc
            case SymOr(operands=ops):
                acc = 0
                for item in ops:
                    acc = arena.bdd_or(acc, self.compile_bool(item))
                    if acc == 1:
                        break
                return acc
            case SymImplies(antecedent=ant, consequent=cons):
                return arena.bdd_implies(self.compile_bool(ant), self.compile_bool(cons))
            case SymIff(left=left, right=right):
                return arena.bdd_iff(self.compile_bool(left), self.compile_bool(right))
            case SymEq(left=left, right=right):
                if left.sort == "bool":
                    return arena.bdd_iff(self.compile_bool(left), self.compile_bool(right))
                lbv = self.compile_bv(left)
                rbv = self.compile_bv(right)
                acc = 1
                for lb, rb in zip(lbv, rbv, strict=True):
                    acc = arena.bdd_and(acc, arena.bdd_iff(lb, rb))
                return acc
            case SymSubmask(sub=sub, sup=sup) | SymSubset(subset_expr=sub, superset_expr=sup):
                sbv = self.compile_bv(sub)
                pbv = self.compile_bv(sup)
                acc = 1
                for sb, pb in zip(sbv, pbv, strict=True):
                    acc = arena.bdd_and(acc, arena.bdd_implies(sb, pb))
                return acc
            case SymUlt(left=left, right=right):
                return self._compile_unsigned_cmp(
                    self.compile_bv(left), self.compile_bv(right), or_equal=False
                )
            case SymUle(left=left, right=right):
                return self._compile_unsigned_cmp(
                    self.compile_bv(left), self.compile_bv(right), or_equal=True
                )
            case SymInSet(element=el, finset=fs):
                el_bits = self.compile_bv(el)
                fs_bits = self.compile_bv(fs)
                acc = 0
                for idx, member_bit in enumerate(fs_bits):
                    idx_match = 1
                    for bit_pos, eb in enumerate(el_bits):
                        target_one = bool((idx >> bit_pos) & 1)
                        idx_match = arena.bdd_and(
                            idx_match, eb if target_one else arena.bdd_not(eb)
                        )
                    acc = arena.bdd_or(acc, arena.bdd_and(idx_match, member_bit))
                return acc
            case _:
                msg = f"Cannot compile non-boolean expression as bool: {expr!r}"
                raise TypeError(msg)

    def compile_bv(self, expr: SymExpr) -> tuple[int, ...]:
        """Compile a bitvector SymExpr into an LSB-first tuple of ROBDD node IDs (memoized)."""
        cached = self._bv_cache.get(expr)
        if cached is not None:
            return cached
        res = self._compile_bv_uncached(expr)
        self._bv_cache[expr] = res
        return res

    def _compile_bv_uncached(self, expr: SymExpr) -> tuple[int, ...]:
        """Compile a bitvector SymExpr into an LSB-first tuple of ROBDD node IDs."""
        arena = self._arena
        match expr:
            case BitVecConst(value=val, width=width):
                return tuple(1 if ((val >> i) & 1) else 0 for i in range(width))
            case BitVecVar() | EnumVar() | EntityVar() | FinSetVar():
                return tuple(
                    arena.var_node(self._level_map[(expr.name, i)]) for i in range(expr.bit_width)
                )
            case SymBitNot(operand=op):
                return tuple(arena.bdd_not(b) for b in self.compile_bv(op))
            case SymBitAnd(left=left, right=right):
                return tuple(
                    arena.bdd_and(a, b)
                    for a, b in zip(self.compile_bv(left), self.compile_bv(right), strict=True)
                )
            case SymBitOr(left=left, right=right):
                return tuple(
                    arena.bdd_or(a, b)
                    for a, b in zip(self.compile_bv(left), self.compile_bv(right), strict=True)
                )
            case _:
                msg = f"Cannot compile boolean expression as bitvector: {expr!r}"
                raise TypeError(msg)

    def _compile_unsigned_cmp(
        self, left_bits: tuple[int, ...], right_bits: tuple[int, ...], *, or_equal: bool
    ) -> int:
        """Compile unsigned ripple comparator (< when or_equal=False, <= when True)."""
        arena = self._arena
        acc = 1 if or_equal else 0
        for a_bit, b_bit in zip(left_bits, right_bits, strict=True):
            strictly_less = arena.bdd_and(arena.bdd_not(a_bit), b_bit)
            bits_equal = arena.bdd_iff(a_bit, b_bit)
            acc = arena.bdd_or(strictly_less, arena.bdd_and(bits_equal, acc))
        return acc


def _decode_assignment(
    sat_bits: Mapping[int, bool],
    level_map: Mapping[tuple[str, int], int],
    variables: Mapping[str, VariableDecl],
) -> dict[str, AssignmentValue]:
    """Decode raw ROBDD bit valuations into human-readable typed values."""
    decoded: dict[str, AssignmentValue] = {}
    for name, var in variables.items():
        if isinstance(var, BoolVar):
            decoded[name] = bool(sat_bits.get(level_map[(name, 0)], False))
            continue

        int_val = 0
        for bit_idx in range(var.bit_width):
            if sat_bits.get(level_map[(name, bit_idx)], False):
                int_val |= 1 << bit_idx

        if isinstance(var, EnumVar):
            decoded[name] = var.choices[int_val]
        elif isinstance(var, EntityVar):
            decoded[name] = f"e{int_val}"
        elif isinstance(var, FinSetVar):
            decoded[name] = tuple(i for i in range(var.universe) if (int_val >> i) & 1)
        else:
            decoded[name] = int_val
    return decoded


def _format_assignment_summary(assignments: Mapping[str, AssignmentValue]) -> str:
    """Format a compact sorted summary string for counterexample diagnostics."""
    parts = [f"{k}={v!r}" for k, v in sorted(assignments.items())]
    return ", ".join(parts)


def extract_obligation_antecedents(obligation: SymExpr) -> tuple[SymExpr, ...]:
    """Extract SymImplies antecedents recursively (conjunction-guarded when nested).

    For `A => (B => C)`, yields `(A, A AND B)` so both the outer trigger and
    every conditioned inner implication branch are verified non-vacuous.
    Recurses through `SymAnd` at any nesting depth within a consequent.
    """
    if isinstance(obligation, SymImplies):
        nested = extract_obligation_antecedents(obligation.consequent)
        if not nested:
            return (obligation.antecedent,)
        guarded = tuple(sym_and(obligation.antecedent, inner) for inner in nested)
        return (obligation.antecedent, *guarded)
    if isinstance(obligation, SymAnd):
        collected: list[SymExpr] = []
        for operand in obligation.operands:
            collected.extend(extract_obligation_antecedents(operand))
        return tuple(collected)
    return ()


def _verify_antecedent_non_vacuity(  # noqa: PLR0913
    *,
    spec: LemmaSpec,
    arena: _RobddArena,
    blaster: _BitBlaster,
    assumptions_bdd: int,
    all_assumptions: Sequence[SymExpr],
    level_map: Mapping[tuple[str, int], int],
    variables: Mapping[str, VariableDecl],
) -> tuple[bool, dict[str, AssignmentValue] | None, int]:
    """Check SAT(all_assumptions AND antecedent) for every top-level SymImplies conjunct."""
    antecedents = extract_obligation_antecedents(spec.obligation)
    if not antecedents:
        witness_bits = arena.extract_sat_bits(assumptions_bdd)
        witness = _decode_assignment(witness_bits, level_map, variables)
        if not all(bool(eval_expr(g, witness)) for g in all_assumptions):
            msg = f"Internal ROBDD non-vacuity witness mismatch on {spec.lemma_id}"
            raise LemmaVerificationInternalError(msg)
        return True, witness, arena.reachable_node_count(assumptions_bdd)

    first_witness: dict[str, AssignmentValue] | None = None
    joint_bdd = assumptions_bdd
    for ant_expr in antecedents:
        ant_bdd = blaster.compile_bool(ant_expr)
        trig_bdd = arena.bdd_and(assumptions_bdd, ant_bdd)
        if trig_bdd == 0:
            return False, None, arena.reachable_node_count(assumptions_bdd, ant_bdd)
        trig_bits = arena.extract_sat_bits(trig_bdd)
        trig_witness = _decode_assignment(trig_bits, level_map, variables)
        if not (
            all(bool(eval_expr(g, trig_witness)) for g in all_assumptions)
            and bool(eval_expr(ant_expr, trig_witness))
        ):
            msg = f"Internal ROBDD antecedent non-vacuity witness mismatch on {spec.lemma_id}"
            raise LemmaVerificationInternalError(msg)
        if first_witness is None:
            first_witness = trig_witness
        joint_bdd = arena.bdd_and(joint_bdd, ant_bdd)

    if joint_bdd != 0:
        joint_witness = _decode_assignment(arena.extract_sat_bits(joint_bdd), level_map, variables)
        if all(bool(eval_expr(g, joint_witness)) for g in (*all_assumptions, *antecedents)):
            return True, joint_witness, arena.reachable_node_count(joint_bdd)

    return True, first_witness, arena.reachable_node_count(assumptions_bdd)


def _verify_mutation_canaries(
    spec: LemmaSpec,
    *,
    max_nodes: int,
) -> int:
    """Compile and cross-verify every MutationCanary via independent eval_expr checks."""
    killed = 0
    canary_cap = max(max_nodes, MAX_BDD_NODES_PER_LEMMA)
    for canary in spec.mutation_canaries:
        c_assumps_raw = (
            canary.defective_assumptions
            if canary.defective_assumptions is not None
            else spec.assumptions
        )
        c_oblig = (
            canary.defective_obligation
            if canary.defective_obligation is not None
            else spec.obligation
        )
        canary_vars = collect_variables(*c_assumps_raw, c_oblig)
        canary_guards = (*domain_constraints_for_vars(canary_vars), *c_assumps_raw)
        c_map = _build_interleaved_order(canary_vars, exprs=(*canary_guards, c_oblig))
        c_arena = _RobddArena(max_nodes=canary_cap)
        c_blaster = _BitBlaster(c_arena, canary_vars, c_map)
        c_assump = 1
        for g in canary_guards:
            c_assump = c_arena.bdd_and(c_assump, c_blaster.compile_bool(g))
        c_refute = c_arena.bdd_and(c_assump, c_arena.bdd_not(c_blaster.compile_bool(c_oblig)))
        if c_refute == 0:
            msg = (
                f"Mutation canary {canary.canary_id!r} on {spec.lemma_id!r} "
                f"survived without counterexample ({canary.description})"
            )
            raise MutationCanarySurvivedError(msg)
        c_cex_bits = c_arena.extract_sat_bits(c_refute)
        c_cex_map = _decode_assignment(c_cex_bits, c_map, canary_vars)
        if not (
            all(bool(eval_expr(g, c_cex_map)) for g in canary_guards)
            and not bool(eval_expr(c_oblig, c_cex_map))
        ):
            msg = (
                f"Internal ROBDD canary counterexample mismatch on "
                f"{spec.lemma_id!r} ({canary.canary_id!r})"
            )
            raise LemmaVerificationInternalError(msg)
        killed += 1
    return killed


def _build_budget_exceeded_metrics(
    *,
    node_counts: list[int],
    max_nodes: int,
    perms_attempted: int,
    in_canary_phase: bool,
    elapsed_ms: float,
) -> ComplexityMetrics:
    """Build ComplexityMetrics for _ComplexityBudgetExceededError without off-by-1 counts."""
    if in_canary_phase:
        canary_cap = max(max_nodes, MAX_BDD_NODES_PER_LEMMA)
        recorded_counts = tuple(node_counts)
        exceed_max = max((*recorded_counts, canary_cap))
        exceed_mean = statistics.fmean(recorded_counts) if recorded_counts else float(canary_cap)
    else:
        recorded_counts = (*node_counts, max_nodes)
        exceed_max = max(recorded_counts)
        exceed_mean = statistics.fmean(recorded_counts)
    exceed_stdev = statistics.pstdev(recorded_counts) if len(recorded_counts) > 1 else 0.0
    exceed_cv = (exceed_stdev / exceed_mean) if exceed_mean > 0.0 else 0.0
    return ComplexityMetrics(
        permutations_checked=max(1, perms_attempted),
        seed_node_counts=recorded_counts,
        max_bdd_nodes=exceed_max,
        mean_bdd_nodes=exceed_mean,
        node_count_cv=exceed_cv,
        solve_time_ms=elapsed_ms,
        stable=False,
    )


class FiniteDomainProver:
    """Deterministic zero-dependency QF_BV ROBDD prover with stability & canary gates."""

    def __init__(
        self,
        *,
        max_nodes_per_lemma: int = MAX_BDD_NODES_PER_LEMMA,
        permutations: int = DEFAULT_PERMUTATIONS,
        cv_ceiling: float = DEFAULT_COMPLEXITY_CV_CEILING,
    ) -> None:
        """Initialize prover bounds and permutation count."""
        self._max_nodes = max_nodes_per_lemma
        self._permutations = max(1, permutations)
        self._cv_ceiling = cv_ceiling

    def prove_lemma(  # noqa: C901, PLR0915
        self,
        spec: LemmaSpec,
        *,
        merkle_sha256: str = "",
        verify_canaries: bool = True,
        permutations_override: int | None = None,
        custom_bit_order: Sequence[tuple[str, int]] | None = None,
    ) -> LemmaProofResult:
        """Prove a LemmaSpec, verifying non-vacuity, stability, and mutation canaries."""
        t0 = time.perf_counter()
        effective_merkle = merkle_sha256 or spec.spec_sha256
        variables = collect_variables(*spec.assumptions, spec.obligation)
        domain_guards = domain_constraints_for_vars(variables)
        all_assumptions = (*domain_guards, *spec.assumptions)

        perm_count = (
            max(1, permutations_override)
            if permutations_override is not None
            else self._permutations
        )
        if custom_bit_order is not None:
            perm_count = 1

        all_exprs = (*all_assumptions, spec.obligation)
        order_partition = (
            _OrderPartition(variables, all_exprs) if custom_bit_order is None else None
        )
        node_counts: list[int] = []
        perms_attempted = 0
        in_canary_phase = False
        try:
            # Permutation 0: Canonical interleaved-bit proof + antecedent non-vacuity check
            perms_attempted = 1
            level_map_0 = _build_interleaved_order(
                variables,
                exprs=all_exprs,
                custom_bit_order=custom_bit_order,
                partition=order_partition,
            )
            arena_0 = _RobddArena(max_nodes=self._max_nodes)
            blaster_0 = _BitBlaster(arena_0, variables, level_map_0)

            assumptions_bdd = 1
            for guard in all_assumptions:
                assumptions_bdd = arena_0.bdd_and(assumptions_bdd, blaster_0.compile_bool(guard))
                if assumptions_bdd == 0:
                    break

            # 1. Mandatory Assumption Non-Vacuity Gate (SAT(Assumptions))
            if assumptions_bdd == 0:
                vac_nodes = arena_0.reachable_node_count(assumptions_bdd)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return LemmaProofResult(
                    lemma_id=spec.lemma_id,
                    tier=spec.tier,
                    domain=spec.domain,
                    spec_sha256=spec.spec_sha256,
                    merkle_sha256=effective_merkle,
                    verdict=ProofVerdict.VACUOUS_ASSUMPTIONS,
                    non_vacuous_witness=None,
                    counterexample=None,
                    complexity=ComplexityMetrics(
                        permutations_checked=1,
                        seed_node_counts=(vac_nodes,),
                        max_bdd_nodes=vac_nodes,
                        mean_bdd_nodes=float(vac_nodes),
                        node_count_cv=0.0,
                        solve_time_ms=elapsed_ms,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                )

            # 2. Refutation Proof: UNSAT(Assumptions AND NOT Obligation)
            obligation_bdd = blaster_0.compile_bool(spec.obligation)
            live_0 = arena_0.reachable_node_count(assumptions_bdd, obligation_bdd)
            negated_goal_bdd = arena_0.bdd_and(assumptions_bdd, arena_0.bdd_not(obligation_bdd))

            if negated_goal_bdd != 0:
                base_witness_bits = arena_0.extract_sat_bits(assumptions_bdd)
                base_witness = _decode_assignment(base_witness_bits, level_map_0, variables)
                if not all(bool(eval_expr(g, base_witness)) for g in all_assumptions):
                    msg = f"Internal ROBDD non-vacuity witness mismatch on {spec.lemma_id}"
                    raise LemmaVerificationInternalError(msg)

                cex_bits = arena_0.extract_sat_bits(negated_goal_bdd)
                cex_map = _decode_assignment(cex_bits, level_map_0, variables)
                if not (
                    all(bool(eval_expr(g, cex_map)) for g in all_assumptions)
                    and not bool(eval_expr(spec.obligation, cex_map))
                ):
                    msg = f"Internal ROBDD counterexample mismatch on {spec.lemma_id}"
                    raise LemmaVerificationInternalError(msg)

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return LemmaProofResult(
                    lemma_id=spec.lemma_id,
                    tier=spec.tier,
                    domain=spec.domain,
                    spec_sha256=spec.spec_sha256,
                    merkle_sha256=effective_merkle,
                    verdict=ProofVerdict.COUNTEREXAMPLE,
                    non_vacuous_witness=base_witness,
                    counterexample=CounterexampleModel(
                        assignments=cex_map,
                        decoded_summary=_format_assignment_summary(cex_map),
                    ),
                    complexity=ComplexityMetrics(
                        permutations_checked=1,
                        seed_node_counts=(live_0,),
                        max_bdd_nodes=live_0,
                        mean_bdd_nodes=float(live_0),
                        node_count_cv=0.0,
                        solve_time_ms=elapsed_ms,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                )

            # 2b. Antecedent-Trigger Non-Vacuity Gate: SAT(all_assumptions AND antecedent)
            non_vac_ok, non_vacuous_witness, vac_reach_nodes = _verify_antecedent_non_vacuity(
                spec=spec,
                arena=arena_0,
                blaster=blaster_0,
                assumptions_bdd=assumptions_bdd,
                all_assumptions=all_assumptions,
                level_map=level_map_0,
                variables=variables,
            )
            if not non_vac_ok:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return LemmaProofResult(
                    lemma_id=spec.lemma_id,
                    tier=spec.tier,
                    domain=spec.domain,
                    spec_sha256=spec.spec_sha256,
                    merkle_sha256=effective_merkle,
                    verdict=ProofVerdict.VACUOUS_ASSUMPTIONS,
                    non_vacuous_witness=None,
                    counterexample=None,
                    complexity=ComplexityMetrics(
                        permutations_checked=1,
                        seed_node_counts=(vac_reach_nodes,),
                        max_bdd_nodes=vac_reach_nodes,
                        mean_bdd_nodes=float(vac_reach_nodes),
                        node_count_cv=0.0,
                        solve_time_ms=elapsed_ms,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                )

            # 3. Seed-Permutation Stability Check (Dafny measure-complexity)
            node_counts.append(live_0)
            spec_key = spec.spec_sha256.encode("ascii")
            for perm_idx in range(1, perm_count):
                perms_attempted = perm_idx + 1
                seed_digest = hmac.new(
                    spec_key, f"perm-{perm_idx}".encode("ascii"), hashlib.sha256
                ).digest()
                level_map_k = _build_interleaved_order(
                    variables,
                    exprs=all_exprs,
                    seed_bytes=seed_digest,
                    partition=order_partition,
                )
                arena_k = _RobddArena(max_nodes=self._max_nodes)
                blaster_k = _BitBlaster(arena_k, variables, level_map_k)

                rng_k = random.Random(int.from_bytes(seed_digest[8:16], "big"))  # noqa: S311
                permuted_assumptions = list(all_assumptions)
                rng_k.shuffle(permuted_assumptions)

                assump_k = 1
                for guard in permuted_assumptions:
                    assump_k = arena_k.bdd_and(assump_k, blaster_k.compile_bool(guard))
                oblig_k = blaster_k.compile_bool(spec.obligation)
                refute_k = arena_k.bdd_and(assump_k, arena_k.bdd_not(oblig_k))
                if refute_k != 0:
                    msg = (
                        f"Permutation {perm_idx} disagreed with canonical UNSAT on {spec.lemma_id}"
                    )
                    raise LemmaVerificationInternalError(msg)
                node_counts.append(arena_k.reachable_node_count(assump_k, oblig_k))

            # 4. Mandatory Mutation-Kill Canaries (cross-verified via eval_expr)
            in_canary_phase = True
            canaries_killed = (
                _verify_mutation_canaries(spec, max_nodes=self._max_nodes)
                if (verify_canaries and spec.mutation_canaries)
                else 0
            )

        except _ComplexityBudgetExceededError:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return LemmaProofResult(
                lemma_id=spec.lemma_id,
                tier=spec.tier,
                domain=spec.domain,
                spec_sha256=spec.spec_sha256,
                merkle_sha256=effective_merkle,
                verdict=ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED,
                non_vacuous_witness=None,
                counterexample=None,
                complexity=_build_budget_exceeded_metrics(
                    node_counts=node_counts,
                    max_nodes=self._max_nodes,
                    perms_attempted=perms_attempted,
                    in_canary_phase=in_canary_phase,
                    elapsed_ms=elapsed_ms,
                ),
                canaries_killed=0,
                canaries_total=len(spec.mutation_canaries),
            )

        mean_nodes = statistics.fmean(node_counts)
        max_nodes = max(node_counts)
        stdev_nodes = statistics.pstdev(node_counts) if len(node_counts) > 1 else 0.0
        cv = (stdev_nodes / mean_nodes) if mean_nodes > 0.0 else 0.0
        is_stable = (max_nodes < MIN_NODES_FOR_CV_GATE) or (cv <= self._cv_ceiling)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return LemmaProofResult(
            lemma_id=spec.lemma_id,
            tier=spec.tier,
            domain=spec.domain,
            spec_sha256=spec.spec_sha256,
            merkle_sha256=effective_merkle,
            verdict=ProofVerdict.PROVEN if is_stable else ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED,
            non_vacuous_witness=non_vacuous_witness,
            counterexample=None,
            complexity=ComplexityMetrics(
                permutations_checked=len(node_counts),
                seed_node_counts=tuple(node_counts),
                max_bdd_nodes=max_nodes,
                mean_bdd_nodes=mean_nodes,
                node_count_cv=cv,
                solve_time_ms=elapsed_ms,
                stable=is_stable,
            ),
            canaries_killed=canaries_killed,
            canaries_total=len(spec.mutation_canaries),
        )
