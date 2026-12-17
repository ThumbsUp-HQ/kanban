"""Deterministic seeded Differential Random Testing (DRT) with delta-shrinking.

Bridges the verification gap between symbolic QF_BV LemmaSpec ASTs and live
production Python security evaluators (AWS Cedar Verification-Guided Development
pattern) using zero external fuzzing libraries.
"""

from __future__ import annotations

import hashlib
import random
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from kanban.security.lemmas.ast import eval_expr, length_prefixed_bytes
from kanban.security.lemmas.primitives import (
    SCOPE_CAPABILITY_MAP,
    TOOL_REQUIRED_CAPABILITIES,
    Capability,
    CredentialBoundary,
    apply_explicit_deny_mask,
    compute_effective_capabilities,
    evaluate_issue_lease_fencing,
    evaluate_s132_cache_partition,
    evaluate_s132_principal_separation,
    get_required_tool_capability,
    lookup_s132_approver_tier,
    parse_token_scope_mask,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from kanban.security.lemmas.dag import LemmaDAG
    from kanban.security.lemmas.types import AssignmentValue, LemmaSpec

    DrtEvalFn = Callable[[LemmaSpec, tuple[int, ...]], tuple[dict[str, AssignmentValue], bool]]

__all__ = [
    "DEFAULT_DRT_SAMPLES",
    "DEFAULT_DRT_SEED",
    "DrtLemmaResult",
    "DrtMismatch",
    "DrtOracleSpec",
    "DrtSuiteReport",
    "DrtVector",
    "run_drt_suite",
    "shrink_drt_vector",
]

DEFAULT_DRT_SEED: Final[int] = 0x5F3759DF00000001
DEFAULT_DRT_SAMPLES: Final[int] = 256

DrtVector = tuple[int, ...]


@dataclass(frozen=True, slots=True)
class DrtOracleSpec:
    """Coordinate bounds and live-evaluator bridge for a single lemma DRT oracle."""

    oracle_id: str
    bounds: tuple[int, ...]
    evaluate: DrtEvalFn


@dataclass(frozen=True, slots=True)
class DrtMismatch:
    """Minimal delta-shrunk counterexample witnessing spec-vs-implementation drift."""

    lemma_id: str
    oracle_id: str
    original_vector: DrtVector
    shrunk_vector: DrtVector
    shrunk_assignments: Mapping[str, AssignmentValue]

    def to_dict(self) -> dict[str, Any]:
        """Serialize mismatch to JSON-safe dictionary."""
        return {
            "lemma_id": self.lemma_id,
            "oracle_id": self.oracle_id,
            "original_vector": list(self.original_vector),
            "shrunk_vector": list(self.shrunk_vector),
            "shrunk_assignments": {
                k: list(v) if isinstance(v, tuple) else v
                for k, v in sorted(self.shrunk_assignments.items())
            },
        }


@dataclass(frozen=True, slots=True)
class DrtLemmaResult:
    """Differential Random Testing result for one oracle-backed LemmaSpec."""

    lemma_id: str
    oracle_id: str
    seed_hex: str
    samples_checked: int
    sample_trace_sha256: str
    passed: bool
    mismatch: DrtMismatch | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize per-lemma DRT result to JSON-safe dictionary."""
        return {
            "lemma_id": self.lemma_id,
            "oracle_id": self.oracle_id,
            "seed_hex": self.seed_hex,
            "samples_checked": self.samples_checked,
            "sample_trace_sha256": self.sample_trace_sha256,
            "passed": self.passed,
            "mismatch": self.mismatch.to_dict() if self.mismatch is not None else None,
        }


@dataclass(frozen=True, slots=True)
class DrtSuiteReport:
    """Aggregate report for a seeded Differential Random Testing run."""

    seed_hex: str
    samples_per_lemma: int
    all_passed: bool
    total_samples_checked: int
    duration_ms: float
    results: tuple[DrtLemmaResult, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize full DRT suite report to JSON-safe dictionary."""
        return {
            "seed_hex": self.seed_hex,
            "samples_per_lemma": self.samples_per_lemma,
            "all_passed": self.all_passed,
            "total_samples_checked": self.total_samples_checked,
            "duration_ms": round(self.duration_ms, 3),
            "results": [r.to_dict() for r in self.results],
        }


def _shrink_candidates_for_value(val: int) -> list[int]:
    """Generate monotonically smaller integer candidates for delta-shrinking."""
    candidates: list[int] = [0]
    if val > 1:
        candidates.append(val // 2)
        for bit in range(val.bit_length()):
            if (val >> bit) & 1:
                cleared = val & ~(1 << bit)
                if cleared not in candidates:
                    candidates.append(cleared)
        if (val - 1) not in candidates:
            candidates.append(val - 1)
    return candidates


def shrink_drt_vector(
    failing_vec: DrtVector,
    predicate_ok: Callable[[DrtVector], bool],
) -> DrtVector:
    """Delta-shrink a failing coordinate tuple toward minimal zero/single-bit values."""
    curr = list(failing_vec)
    improved = True
    while improved:
        improved = False
        for idx, val in enumerate(curr):
            if val == 0:
                continue
            for cand in _shrink_candidates_for_value(val):
                trial = list(curr)
                trial[idx] = cand
                if not predicate_ok(tuple(trial)):
                    curr = trial
                    improved = True
                    break
    return tuple(curr)


def _eval_lemma_holds(spec: LemmaSpec, env: Mapping[str, AssignmentValue]) -> bool:
    """Check that live evaluator environment satisfies all assumptions and obligation."""
    return all(bool(eval_expr(a, env)) for a in spec.assumptions) and bool(
        eval_expr(spec.obligation, env)
    )


class _MockUrl:
    __slots__ = ("path",)

    def __init__(self, path: str) -> None:
        self.path = path


class _MockRequest:
    __slots__ = ("method", "scope", "url")

    def __init__(self, method: str, path: str) -> None:
        self.method = method
        self.url = _MockUrl(path)
        self.scope: dict[str, Any] = {"type": "http", "headers": []}


@dataclass(frozen=True, slots=True)
class _MockCaller:
    credential_boundary: CredentialBoundary


_CANONICAL_UUIDS: Final[tuple[uuid.UUID, ...]] = (
    uuid.UUID("00000000-0000-7000-8000-000000000000"),
    uuid.UUID("00000000-0000-7000-8000-000000000001"),
    uuid.UUID("00000000-0000-7000-8000-000000000002"),
    uuid.UUID("00000000-0000-7000-8000-000000000003"),
)

_SCOPE_KEYS: Final[tuple[str, ...]] = tuple(sorted(SCOPE_CAPABILITY_MAP))
_TOOL_NAMES: Final[tuple[str, ...]] = tuple(sorted(TOOL_REQUIRED_CAPABILITIES))


def _oracle_cidr_allows_ip(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    has_cidr = bool(vec[0])
    ip_kind = vec[1]  # 0=None, 1="", 2="not-an-ip", 3="192.168.1.9", 4="10.42.1.7"
    raw_ips: tuple[str | None, ...] = (None, "   ", "not-an-ip", "192.168.1.9", "10.42.1.7")
    raw_ip = raw_ips[ip_kind]
    boundary = CredentialBoundary(allowed_cidrs=("10.0.0.0/8",) if has_cidr else ())
    live_allowed = boundary.allows_ip(raw_ip)

    env: dict[str, AssignmentValue] = {
        "has_cidr": has_cidr,
        "ip_present": ip_kind >= 2,  # noqa: PLR2004
        "ip_valid": ip_kind >= 3,  # noqa: PLR2004
        "ip_matches": ip_kind == 4,  # noqa: PLR2004
        "cidr_allowed": live_allowed,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_explicit_deny(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    d_allow, g_allow, d_deny, g_deny = vec
    live_eff = int(apply_explicit_deny_mask(d_allow | g_allow, d_deny | g_deny))
    env: dict[str, AssignmentValue] = {
        "direct_allow": d_allow,
        "group_allow": g_allow,
        "direct_deny": d_deny,
        "group_deny": g_deny,
        "effective_mask": live_eff,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_obo_effective_caps(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    h_mask, a_mask, scope_idx, b_mask, h_active_i, is_obo_i, a_active_i, proj_idx, allow_mask = vec
    scope_name = _SCOPE_KEYS[scope_idx]
    tok_mask = int(parse_token_scope_mask((scope_name,)))
    human_active = bool(h_active_i)
    is_obo = bool(is_obo_i)
    agent_active = bool(a_active_i)

    proj_set = frozenset(_CANONICAL_UUIDS[i] for i in range(4) if (allow_mask >> i) & 1)
    boundary = CredentialBoundary(
        scope_tier="project",
        project_allowlist=proj_set,
        capability_mask=b_mask,
    )
    target_proj = _CANONICAL_UUIDS[proj_idx]
    proj_allowed = boundary.allows_project(target_proj)

    if not human_active or (is_obo and not agent_active):
        live_caps = 0
    else:
        base = (h_mask & a_mask & tok_mask) if is_obo else (h_mask & tok_mask)
        eff_obj = compute_effective_capabilities(
            Capability(base), _MockCaller(boundary), project_id=target_proj
        )
        live_caps = int(eff_obj) if isinstance(eff_obj, (Capability, int)) else 0

    env: dict[str, AssignmentValue] = {
        "human_mask": h_mask,
        "agent_mask": a_mask,
        "token_mask": tok_mask,
        "boundary_mask": b_mask,
        "obo_effective": live_caps,
        "human_active": human_active,
        "is_obo": is_obo,
        "agent_active": agent_active,
        "project_allowed": proj_allowed,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_mcp_connection_scope(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    key_proj_mask, req_proj_mask, key_ws_idx, req_ws_idx, ws_pinned_i, global_req_i = vec
    key_proj_uuids = frozenset(_CANONICAL_UUIDS[i] for i in range(4) if (key_proj_mask >> i) & 1)
    req_proj_uuids = frozenset(_CANONICAL_UUIDS[i] for i in range(4) if (req_proj_mask >> i) & 1)
    ws_pinned = bool(ws_pinned_i)
    is_multi_global = bool(global_req_i) and len(key_proj_uuids) > 1

    ws_allow = (
        frozenset({_CANONICAL_UUIDS[key_ws_idx]}) if ws_pinned else frozenset(_CANONICAL_UUIDS)
    )
    boundary = CredentialBoundary(
        scope_tier="project",
        workspace_allowlist=ws_allow,
        project_allowlist=key_proj_uuids,
    )
    ws_ok = boundary.allows_workspace(_CANONICAL_UUIDS[req_ws_idx])
    projs_ok = all(boundary.allows_project(p) for p in req_proj_uuids)
    accepted = (not is_multi_global) and ws_ok and projs_ok
    eff_tuple = (
        tuple(i for i in range(4) if ((key_proj_mask & req_proj_mask) >> i) & 1) if accepted else ()
    )

    env: dict[str, AssignmentValue] = {
        "key_projects": tuple(i for i in range(4) if (key_proj_mask >> i) & 1),
        "req_projects": tuple(i for i in range(4) if (req_proj_mask >> i) & 1),
        "eff_projects": eff_tuple,
        "key_ws": f"e{key_ws_idx}",
        "req_ws": f"e{req_ws_idx}",
        "key_ws_pinned": ws_pinned,
        "multi_proj_global_req": is_multi_global,
        "conn_accepted": accepted,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_mcp_surface_confinement(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    from kanban.api.problems import ProblemException  # noqa: PLC0415

    surf_idx, path_idx, method_idx, tool_idx, bnd_mask = vec
    surfaces = ("admin", "agent", "docs")
    paths = ("/api/v1/admin/users", "/api/v1/docs/1", "/api/v1/issues/1")
    methods = ("GET", "POST")

    surf_val = surfaces[surf_idx]
    path_val = paths[path_idx]
    method_val = methods[method_idx]
    req_cap = int(get_required_tool_capability(_TOOL_NAMES[tool_idx]))

    boundary = CredentialBoundary(surface=surf_val, capability_mask=bnd_mask)
    req_ok = True
    try:
        boundary.validate_request(_MockRequest(method_val, path_val))  # type: ignore[arg-type]
    except ProblemException:
        req_ok = False
    cap_ok = (bnd_mask & req_cap) == req_cap
    permitted = req_ok and cap_ok

    env: dict[str, AssignmentValue] = {
        "surf_var": surf_val,
        "is_admin_path": path_val.startswith("/api/v1/admin"),
        "is_mutation_method": method_val != "GET",
        "is_doc_path": path_val.startswith(("/api/v1/docs", "/api/v1/pages", "/api/v1/stickies")),
        "tool_req_cap": req_cap,
        "bnd_cap_mask": bnd_mask,
        "call_permitted": permitted,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_script_depth_guard(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    from kanban.api.middleware.script_depth import evaluate_script_depth_headers  # noqa: PLC0415

    depth_val, dup_i, nondigit_i, target_i = vec
    dup_hdr = bool(dup_i)
    nondigit_hdr = bool(nondigit_i)
    targets_protected = bool(target_i)

    headers: list[tuple[bytes, bytes]] = []
    if nondigit_hdr:
        headers.append((b"x-kanban-script-depth", b"nan"))
    elif dup_hdr:
        headers.extend(
            [
                (b"x-kanban-script-depth", str(depth_val).encode("ascii")),
                (b"x-kanban-script-depth", b"0"),
            ]
        )
    elif depth_val > 0:
        headers.append((b"x-kanban-script-depth", str(depth_val).encode("ascii")))

    hdr_blocked, _, _ = evaluate_script_depth_headers(headers)
    live_blocked = targets_protected and hdr_blocked

    env: dict[str, AssignmentValue] = {
        "inbound_depth": depth_val,
        "dup_hdr": dup_hdr,
        "nondigit_hdr": nondigit_hdr,
        "targets_script_or_mcp": targets_protected,
        "blocked_409": live_blocked,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_s132_escalation(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    sc_idx, md_idx, req_i, ap1_i, ap2_i, has_ap2_i, appr_i, hmac_i, man_i = vec
    scopes = ("PROJECT", "WORKSPACE", "SERVER")
    modes = ("INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP")
    sc_val = scopes[sc_idx]
    md_val = modes[md_idx]
    has_ap2 = bool(has_ap2_i)
    appr_ok = bool(appr_i)
    hmac_ok = bool(hmac_i)
    man_ok = bool(man_i)

    combo_valid, req_tier = lookup_s132_approver_tier(sc_val, md_val)
    cache_ok = False
    if combo_valid:
        cache_ok, _ = evaluate_s132_cache_partition(sc_val, md_val, b"h" * 32)

    sod_ok, _ = evaluate_s132_principal_separation(
        req_tier,
        requester_id=req_i,
        primary_approver_id=ap1_i,
        secondary_approver_id=ap2_i if has_ap2 else None,
    )
    if not combo_valid:
        authorized = False
    elif req_tier is None:
        authorized = True
    else:
        authorized = appr_ok and hmac_ok and man_ok and sod_ok

    env: dict[str, AssignmentValue] = {
        "target_scope": sc_val,
        "cred_mode": md_val,
        "requester": f"e{req_i}",
        "approver_1": f"e{ap1_i}",
        "approver_2": f"e{ap2_i}",
        "has_approver_2": has_ap2,
        "approval_ok": appr_ok,
        "hmac_ok_s132": hmac_ok,
        "manifest_ok": man_ok,
        "cache_allowed": cache_ok,
        "exec_authorized": authorized,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_lease_fencing(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    curr_tok, pres_tok, active_i, holder_i, caller_i = vec
    lease_active = bool(active_i)
    committed, _ = evaluate_issue_lease_fencing(
        current_fencing_token=curr_tok,
        presented_fencing_token=pres_tok,
        lease_active=lease_active,
        lease_holder_id=holder_i,
        caller_id=caller_i,
    )
    env: dict[str, AssignmentValue] = {
        "curr_token": curr_tok,
        "presented_token": pres_tok,
        "lease_active": lease_active,
        "holder": f"e{holder_i}",
        "caller": f"e{caller_i}",
        "mutation_committed": committed,
    }
    return env, _eval_lemma_holds(spec, env)


_BUILTIN_ORACLES: Final[dict[str, DrtOracleSpec]] = {
    "cidr_allows_ip": DrtOracleSpec("cidr_allows_ip", (1, 4), _oracle_cidr_allows_ip),
    "explicit_deny": DrtOracleSpec("explicit_deny", (255, 255, 255, 255), _oracle_explicit_deny),
    "obo_effective_caps": DrtOracleSpec(
        "obo_effective_caps",
        (255, 255, len(_SCOPE_KEYS) - 1, 255, 1, 1, 1, 3, 15),
        _oracle_obo_effective_caps,
    ),
    "mcp_connection_scope": DrtOracleSpec(
        "mcp_connection_scope", (15, 15, 3, 3, 1, 1), _oracle_mcp_connection_scope
    ),
    "mcp_surface_confinement": DrtOracleSpec(
        "mcp_surface_confinement",
        (2, 2, 1, len(_TOOL_NAMES) - 1, 255),
        _oracle_mcp_surface_confinement,
    ),
    "script_depth_guard": DrtOracleSpec(
        "script_depth_guard", (15, 1, 1, 1), _oracle_script_depth_guard
    ),
    "s132_escalation": DrtOracleSpec(
        "s132_escalation", (2, 2, 3, 3, 3, 1, 1, 1, 1), _oracle_s132_escalation
    ),
    "lease_fencing": DrtOracleSpec("lease_fencing", (255, 255, 1, 3, 3), _oracle_lease_fencing),
}


def _generate_seeded_vectors(
    bounds: tuple[int, ...], *, rng: random.Random, count: int
) -> list[DrtVector]:
    """Generate boundary corner vectors plus `count` deterministic PRNG vectors."""
    corners: list[DrtVector] = [
        tuple(0 for _ in bounds),
        tuple(bounds),
        tuple(min(b, 0x55 if b >= 0xFF else 1) for b in bounds),  # noqa: PLR2004
    ]
    vectors: list[DrtVector] = []
    for corner in corners:
        if len(vectors) < count:
            vectors.append(corner)
    while len(vectors) < count:
        vectors.append(tuple(rng.randint(0, b) for b in bounds))
    return vectors


def run_drt_suite(
    dag: LemmaDAG,
    *,
    seed: int = DEFAULT_DRT_SEED,
    samples_per_lemma: int = DEFAULT_DRT_SAMPLES,
    oracle_overrides: Mapping[str, DrtOracleSpec] | None = None,
) -> DrtSuiteReport:
    """Run seeded Differential Random Testing across all oracle-backed lemmas in `dag`."""
    if samples_per_lemma < 1:
        msg = f"samples_per_lemma must be >= 1, got {samples_per_lemma}"
        raise ValueError(msg)

    t0 = time.perf_counter()
    oracles = dict(_BUILTIN_ORACLES)
    if oracle_overrides is not None:
        oracles.update(oracle_overrides)

    seed_hex = f"0x{seed:016x}"
    results: list[DrtLemmaResult] = []
    total_checked = 0

    for spec in dag.topological_specs():
        if spec.drt_oracle_id is None:
            continue
        oracle = oracles.get(spec.drt_oracle_id)
        if oracle is None:
            msg = (
                f"Lemma {spec.lemma_id!r} references unregistered DRT oracle {spec.drt_oracle_id!r}"
            )
            raise KeyError(msg)

        lemma_seed = int.from_bytes(
            hashlib.sha256(
                length_prefixed_bytes(seed_hex, spec.lemma_id, oracle.oracle_id)
            ).digest()[:8],
            "big",
        )
        rng = random.Random(lemma_seed)  # noqa: S311
        vectors = _generate_seeded_vectors(oracle.bounds, rng=rng, count=samples_per_lemma)

        trace_hasher = hashlib.sha256()
        mismatch: DrtMismatch | None = None
        checked_here = 0

        for vec in vectors:
            checked_here += 1
            trace_hasher.update(length_prefixed_bytes(*(str(x) for x in vec)))
            _, ok = oracle.evaluate(spec, vec)
            if not ok:

                def _candidate_ok(
                    candidate: DrtVector,
                    _oracle: DrtOracleSpec = oracle,
                    _spec: LemmaSpec = spec,
                ) -> bool:
                    return _oracle.evaluate(_spec, candidate)[1]

                shrunk_vec = shrink_drt_vector(vec, _candidate_ok)
                shrunk_env, _ = oracle.evaluate(spec, shrunk_vec)
                mismatch = DrtMismatch(
                    lemma_id=spec.lemma_id,
                    oracle_id=oracle.oracle_id,
                    original_vector=vec,
                    shrunk_vector=shrunk_vec,
                    shrunk_assignments=shrunk_env,
                )
                break

        total_checked += checked_here
        results.append(
            DrtLemmaResult(
                lemma_id=spec.lemma_id,
                oracle_id=oracle.oracle_id,
                seed_hex=f"0x{lemma_seed:016x}",
                samples_checked=checked_here,
                sample_trace_sha256=trace_hasher.hexdigest(),
                passed=mismatch is None,
                mismatch=mismatch,
            )
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return DrtSuiteReport(
        seed_hex=seed_hex,
        samples_per_lemma=samples_per_lemma,
        all_passed=all(r.passed for r in results),
        total_samples_checked=total_checked,
        duration_ms=elapsed_ms,
        results=tuple(results),
    )
