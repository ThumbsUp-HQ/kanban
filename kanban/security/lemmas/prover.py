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
import math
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
)
from kanban.security.lemmas.types import (
    AssignmentValue,
    ComplexityMetrics,
    CounterexampleModel,
    LemmaProofResult,
    LemmaSpec,
    LemmaTier,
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
]

MAX_BDD_NODES_PER_LEMMA: Final[int] = 16_384
GLOBAL_MAX_BDD_NODES: Final[int] = 65_536
DEFAULT_PERMUTATIONS: Final[int] = 8
DEFAULT_COMPLEXITY_CV_CEILING: Final[float] = 0.15
MIN_NODES_FOR_CV_GATE: Final[int] = 32
_FIRST_VAR_NODE: Final[int] = 2


class _ComplexityBudgetExceededError(Exception):
    """Internal signal raised when ROBDD node allocation exceeds configured cap."""


class MutationCanarySurvivedError(RuntimeError):
    """Raised when a registered defective mutation canary fails to produce COUNTEREXAMPLE."""


class LemmaVerificationInternalError(RuntimeError):
    """Raised if an extracted ROBDD model disagrees with independent concrete evaluation."""


class _RobddArena:
    """Hash-consed Reduced Ordered Binary Decision Diagram arena."""

    __slots__ = ("_ite_memo", "_max_nodes", "_nodes", "_unique")

    def __init__(self, *, max_nodes: int = MAX_BDD_NODES_PER_LEMMA) -> None:
        self._max_nodes = min(max_nodes, GLOBAL_MAX_BDD_NODES)
        # Terminal 0 = FALSE, Terminal 1 = TRUE
        self._nodes: list[tuple[int, int, int]] = [(-1, 0, 0), (-1, 1, 1)]
        self._unique: dict[tuple[int, int, int], int] = {}
        self._ite_memo: dict[tuple[int, int, int], int] = {}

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
        key = (level, low, high)
        existing = self._unique.get(key)
        if existing is not None:
            return existing
        if len(self._nodes) >= self._max_nodes:
            raise _ComplexityBudgetExceededError
        node_id = len(self._nodes)
        self._nodes.append(key)
        self._unique[key] = node_id
        return node_id

    def var_node(self, level: int) -> int:
        """Return ROBDD node testing variable at given level."""
        return self.mk_node(level, 0, 1)

    def ite(self, f: int, g: int, h: int) -> int:
        """Compute canonical If-Then-Else: (f AND g) OR (NOT f AND h)."""
        if f == 1:
            return g
        if f == 0:
            return h
        if g == 1 and h == 0:
            return f
        if g == h:
            return g

        memo_key = (f, g, h)
        cached = self._ite_memo.get(memo_key)
        if cached is not None:
            return cached

        nodes = self._nodes
        fn = nodes[f]
        gn = nodes[g]
        hn = nodes[h]
        top = math.inf
        if f >= _FIRST_VAR_NODE:
            top = fn[0]
        if g >= _FIRST_VAR_NODE and gn[0] < top:
            top = gn[0]
        if h >= _FIRST_VAR_NODE and hn[0] < top:
            top = hn[0]
        top_level = int(top)

        f_low, f_high = (fn[1], fn[2]) if fn[0] == top_level else (f, f)
        g_low, g_high = (gn[1], gn[2]) if gn[0] == top_level else (g, g)
        h_low, h_high = (hn[1], hn[2]) if hn[0] == top_level else (h, h)

        res_low = self.ite(f_low, g_low, h_low)
        res_high = self.ite(f_high, g_high, h_high)
        res = self.mk_node(top_level, res_low, res_high)
        self._ite_memo[memo_key] = res
        return res

    def bdd_not(self, a: int) -> int:
        """Negate ROBDD node."""
        return self.ite(a, 0, 1)

    def bdd_and(self, a: int, b: int) -> int:
        """Conjoin two ROBDD nodes."""
        return self.ite(a, b, 0)

    def bdd_or(self, a: int, b: int) -> int:
        """Disjoin two ROBDD nodes."""
        return self.ite(a, 1, b)

    def bdd_iff(self, a: int, b: int) -> int:
        """Bi-implication of two ROBDD nodes."""
        return self.ite(a, b, self.bdd_not(b))

    def bdd_implies(self, a: int, b: int) -> int:
        """Implication (a => b) of two ROBDD nodes."""
        return self.ite(a, b, 1)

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


def _interleave_component_bits(
    comp: Sequence[_BvDecl],
    rng: random.Random | None,
) -> list[tuple[str, int]]:
    """Interleave LSB-to-MSB bit slices within a single connected bitvector component."""
    non_finset = sorted(
        (v for v in comp if not isinstance(v, FinSetVar)),
        key=lambda v: (v.bit_width, v.name),
    )
    finset = sorted(
        (v for v in comp if isinstance(v, FinSetVar)),
        key=lambda v: (v.bit_width, v.name),
    )
    if rng is not None:
        rng.shuffle(non_finset)
        rng.shuffle(finset)
    comp_ordered = [*non_finset, *finset]
    comp_width = max(v.bit_width for v in comp_ordered)
    pairs: list[tuple[str, int]] = []
    for bit_idx in range(comp_width):
        pairs.extend((v.name, bit_idx) for v in comp_ordered if bit_idx < v.bit_width)
    return pairs


def _build_interleaved_order(
    variables: Mapping[str, VariableDecl],
    *,
    exprs: Sequence[SymExpr] = (),
    seed_bytes: bytes | None = None,
    custom_bit_order: Sequence[tuple[str, int]] | None = None,
) -> dict[tuple[str, int], int]:
    """Assign ROBDD variable levels using component-local bit-slice interleaving.

    Connected bitvector variables (co-occurring in atomic relations) are interleaved
    together LSB-to-MSB so unrelated predicates never cross-cut bit slices. When
    seed_bytes is provided, deterministically permutes component order, intra-component
    variable precedence, and boolean group order (Dafny measure-complexity pattern).
    """
    if custom_bit_order is not None:
        return {pair: idx for idx, pair in enumerate(custom_bit_order)}

    bv_by_name: dict[str, _BvDecl] = {}
    bool_vars: list[BoolVar] = []
    for name, var in variables.items():
        if isinstance(var, BoolVar):
            bool_vars.append(var)
        else:
            bv_by_name[name] = var

    rng: random.Random | None = None
    if seed_bytes is not None:
        seed_int = int.from_bytes(seed_bytes[:8], "big")
        rng = random.Random(seed_int)  # noqa: S311

    raw_components = _group_bv_components(bv_by_name, exprs) if bv_by_name else []
    components = _order_components_by_width(raw_components, rng)

    ordered_pairs: list[tuple[str, int]] = []
    for comp in components:
        ordered_pairs.extend(_interleave_component_bits(comp, rng))

    trigger_bools, input_bools, output_bools = _partition_bool_names(bool_vars, exprs)
    if rng is not None:
        rng.shuffle(trigger_bools)
        rng.shuffle(input_bools)
        rng.shuffle(output_bools)
    ordered_pairs.extend((name, 0) for name in trigger_bools)
    ordered_pairs.extend((name, 0) for name in input_bools)
    ordered_pairs.extend((name, 0) for name in output_bools)

    return {pair: level for level, pair in enumerate(ordered_pairs)}


class _BitBlaster:
    """Compiles SymExpr trees into ROBDD boolean and bitvector nodes."""

    __slots__ = ("_arena", "_level_map", "_vars")

    def __init__(
        self,
        arena: _RobddArena,
        variables: Mapping[str, VariableDecl],
        level_map: Mapping[tuple[str, int], int],
    ) -> None:
        self._arena = arena
        self._vars = variables
        self._level_map = level_map

    def compile_bool(self, expr: SymExpr) -> int:  # noqa: C901, PLR0911, PLR0912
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

    def prove_lemma(  # noqa: C901, PLR0912, PLR0915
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
            permutations_override
            if permutations_override is not None
            else (
                self._permutations
                if spec.tier in (LemmaTier.INVARIANT, LemmaTier.THEOREM)
                else min(2, self._permutations)
            )
        )
        if custom_bit_order is not None:
            perm_count = 1

        all_exprs = (*all_assumptions, spec.obligation)
        try:
            # Permutation 0: Canonical interleaved-bit proof + non-vacuity check
            level_map_0 = _build_interleaved_order(
                variables, exprs=all_exprs, custom_bit_order=custom_bit_order
            )
            arena_0 = _RobddArena(max_nodes=self._max_nodes)
            blaster_0 = _BitBlaster(arena_0, variables, level_map_0)

            assumptions_bdd = 1
            for guard in all_assumptions:
                assumptions_bdd = arena_0.bdd_and(assumptions_bdd, blaster_0.compile_bool(guard))
                if assumptions_bdd == 0:
                    break

            # 1. Mandatory Non-Vacuity Gate (SAT(Assumptions))
            if assumptions_bdd == 0:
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
                        seed_node_counts=(arena_0.node_count,),
                        max_bdd_nodes=arena_0.node_count,
                        mean_bdd_nodes=float(arena_0.node_count),
                        node_count_cv=0.0,
                        solve_time_ms=elapsed_ms,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                )

            witness_bits = arena_0.extract_sat_bits(assumptions_bdd)
            non_vacuous_witness = _decode_assignment(witness_bits, level_map_0, variables)
            if not all(bool(eval_expr(g, non_vacuous_witness)) for g in all_assumptions):
                msg = f"Internal ROBDD non-vacuity witness mismatch on {spec.lemma_id}"
                raise LemmaVerificationInternalError(msg)

            # 2. Refutation Proof: UNSAT(Assumptions AND NOT Obligation)
            obligation_bdd = blaster_0.compile_bool(spec.obligation)
            negated_goal_bdd = arena_0.bdd_and(assumptions_bdd, arena_0.bdd_not(obligation_bdd))

            if negated_goal_bdd != 0:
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
                    non_vacuous_witness=non_vacuous_witness,
                    counterexample=CounterexampleModel(
                        assignments=cex_map,
                        decoded_summary=_format_assignment_summary(cex_map),
                    ),
                    complexity=ComplexityMetrics(
                        permutations_checked=1,
                        seed_node_counts=(arena_0.node_count,),
                        max_bdd_nodes=arena_0.node_count,
                        mean_bdd_nodes=float(arena_0.node_count),
                        node_count_cv=0.0,
                        solve_time_ms=elapsed_ms,
                        stable=True,
                    ),
                    canaries_killed=0,
                    canaries_total=len(spec.mutation_canaries),
                )

            # 3. Seed-Permutation Stability Check (Dafny measure-complexity)
            live_0 = arena_0.reachable_node_count(assumptions_bdd, obligation_bdd)
            node_counts: list[int] = [live_0]
            spec_key = spec.spec_sha256.encode("ascii")
            for perm_idx in range(1, perm_count):
                seed_digest = hmac.new(
                    spec_key, f"perm-{perm_idx}".encode("ascii"), hashlib.sha256
                ).digest()
                level_map_k = _build_interleaved_order(
                    variables, exprs=all_exprs, seed_bytes=seed_digest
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

            # 4. Mandatory Mutation-Kill Canaries
            canaries_killed = 0
            if verify_canaries and spec.mutation_canaries:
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
                    c_arena = _RobddArena(max_nodes=self._max_nodes)
                    c_blaster = _BitBlaster(c_arena, canary_vars, c_map)
                    c_assump = 1
                    for g in canary_guards:
                        c_assump = c_arena.bdd_and(c_assump, c_blaster.compile_bool(g))
                    c_refute = c_arena.bdd_and(
                        c_assump, c_arena.bdd_not(c_blaster.compile_bool(c_oblig))
                    )
                    if c_refute == 0:
                        msg = (
                            f"Mutation canary {canary.canary_id!r} on {spec.lemma_id!r} "
                            f"survived without counterexample ({canary.description})"
                        )
                        raise MutationCanarySurvivedError(msg)
                    canaries_killed += 1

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
                complexity=ComplexityMetrics(
                    permutations_checked=1,
                    seed_node_counts=(self._max_nodes,),
                    max_bdd_nodes=self._max_nodes,
                    mean_bdd_nodes=float(self._max_nodes),
                    node_count_cv=0.0,
                    solve_time_ms=elapsed_ms,
                    stable=False,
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
