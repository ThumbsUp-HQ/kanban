# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Deterministic seeded Differential Random Testing (DRT) with 1D & 2D delta-shrinking.

Bridges the verification gap between symbolic QF_BV LemmaSpec ASTs and live
production Python security evaluators (AWS Cedar Verification-Guided Development
pattern) using zero external fuzzing libraries and zero static `database`/`mcp`
AST imports (preserving `import-linter` layer boundaries).
"""

from __future__ import annotations

import atexit
import hashlib
import hmac
import importlib
import random
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from kanban.security.lemmas.ast import (
    BoolVar,
    SymIff,
    SymImplies,
    SymNot,
    eval_expr,
    length_prefixed_bytes,
    sym_and,
)
from kanban.security.lemmas.attenuation import (
    MAX_DELEGATION_DEPTH,
    MAX_EPHEMERAL_CALLS,
    MAX_EPHEMERAL_TTL_NS,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import (
    SCOPE_CAPABILITY_MAP,
    TOOL_REQUIRED_CAPABILITIES,
    Capability,
    CredentialBoundary,
    apply_explicit_deny_mask,
    compute_effective_capabilities,
    evaluate_issue_lease_fencing,
    evaluate_s132_principal_separation,
    get_required_tool_capability,
    parse_token_scope_mask,
)
from kanban.security.lemmas.receipts import (
    ReceiptValidationError,
    build_lemma_proof_receipt,
    verify_lemma_proof_receipt,
)
from kanban.security.lemmas.types import (
    AssignmentValue,
    LemmaDomain,
    LemmaSpec,
    LemmaTier,
)
from kanban.security.lemmas.witness import (
    DEFAULT_WITNESS_TTL_NS,
    WitnessBindingError,
    WitnessForgeryError,
    _mint_witness,
    combine_witnesses,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from types import ModuleType

    from kanban.security.lemmas.dag import LemmaDAG

    DrtEvalFn = Callable[[LemmaSpec, tuple[int, ...]], tuple[dict[str, AssignmentValue], bool]]

__all__ = [
    "DEFAULT_DRT_SAMPLES",
    "DEFAULT_DRT_SEED",
    "EXTENDED_DRT_ORACLE_IDS",
    "DrtLemmaResult",
    "DrtMismatch",
    "DrtOracleSpec",
    "DrtSuiteReport",
    "DrtVector",
    "build_extended_drt_specs",
    "get_builtin_drt_oracles",
    "run_drt_suite",
    "run_extended_drt_suite",
    "shrink_drt_vector",
]

DEFAULT_DRT_SEED: Final[int] = 0x5F3759DF00000001
DEFAULT_DRT_SAMPLES: Final[int] = 256
EXTENDED_DRT_ORACLE_IDS: Final[tuple[str, ...]] = (
    "amep_attenuation_chain",
    "gdp_lemma_witness",
    "lemma_proof_receipt",
    "dsn_secret_and_host",
    "verification_proof_validation",
)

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


def _pair_shrink_candidates(val_i: int, val_j: int) -> list[tuple[int, int]]:
    """Generate coupled 2-coordinate shrink candidates strictly reducing `val_i + val_j`."""
    if val_i <= 0 or val_j <= 0:
        return []
    raw_candidates: list[tuple[int, int]] = [(0, 0)]
    if val_i == val_j:
        raw_candidates.extend((c, c) for c in _shrink_candidates_for_value(val_i))
    raw_candidates.append((val_i // 2, val_j // 2))
    common_bits = val_i & val_j
    raw_candidates.extend(
        (val_i & ~(1 << bit), val_j & ~(1 << bit))
        for bit in range(common_bits.bit_length())
        if (common_bits >> bit) & 1
    )
    raw_candidates.append((val_i - 1, val_j - 1))
    raw_candidates.extend(
        (ci, cj) for ci in (0, val_i // 2, val_i - 1) for cj in (0, val_j // 2, val_j - 1)
    )
    pairs: list[tuple[int, int]] = []
    limit_sum = val_i + val_j
    for ci, cj in raw_candidates:
        if (
            0 <= ci <= val_i
            and 0 <= cj <= val_j
            and (ci + cj) < limit_sum
            and (ci, cj) not in pairs
        ):
            pairs.append((ci, cj))
    return pairs


def _try_shrink_single_coord(
    curr: list[int],
    predicate_ok: Callable[[DrtVector], bool],
) -> bool:
    for idx, val in enumerate(curr):
        if val == 0:
            continue
        for cand in _shrink_candidates_for_value(val):
            trial = list(curr)
            trial[idx] = cand
            if not predicate_ok(tuple(trial)):
                curr[idx] = cand
                return True
    return False


def _try_shrink_coord_pair(
    curr: list[int],
    predicate_ok: Callable[[DrtVector], bool],
) -> bool:
    dim = len(curr)
    for i in range(dim):
        for j in range(i + 1, dim):
            for ci, cj in _pair_shrink_candidates(curr[i], curr[j]):
                trial = list(curr)
                trial[i] = ci
                trial[j] = cj
                if not predicate_ok(tuple(trial)):
                    curr[i] = ci
                    curr[j] = cj
                    return True
    return False


def shrink_drt_vector(
    failing_vec: DrtVector,
    predicate_ok: Callable[[DrtVector], bool],
) -> DrtVector:
    """Delta-shrink a failing coordinate tuple via 1-coordinate and coupled 2-coordinate passes."""
    curr = list(failing_vec)
    while _try_shrink_single_coord(curr, predicate_ok) or _try_shrink_coord_pair(
        curr, predicate_ok
    ):
        pass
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

    def __init__(self, method: str, path: str, *, client_ip: str | None = None) -> None:
        self.method = method
        self.url = _MockUrl(path)
        self.scope: dict[str, Any] = {
            "type": "http",
            "path": path,
            "method": method,
            "headers": [],
            "client": (client_ip, 44321) if client_ip is not None else None,
        }


@dataclass(frozen=True, slots=True)
class _MockCaller:
    credential_boundary: CredentialBoundary


class _FakeWitnessSession:
    __slots__ = ("_in_tx", "info")

    def __init__(self, epoch: int | None, *, in_tx: bool = True) -> None:
        self.info: dict[str, object] = {} if epoch is None else {"rls_tx_epoch": epoch}
        self._in_tx = in_tx

    def in_transaction(self) -> bool:
        return self._in_tx


_CANONICAL_UUIDS: Final[tuple[uuid.UUID, ...]] = (
    uuid.UUID("00000000-0000-7000-8000-000000000000"),
    uuid.UUID("00000000-0000-7000-8000-000000000001"),
    uuid.UUID("00000000-0000-7000-8000-000000000002"),
    uuid.UUID("00000000-0000-7000-8000-000000000003"),
)

_SCOPE_KEYS: Final[tuple[str, ...]] = tuple(sorted(SCOPE_CAPABILITY_MAP))
_TOOL_NAMES: Final[tuple[str, ...]] = tuple(sorted(TOOL_REQUIRED_CAPABILITIES))


# =============================================================================
# Lazy Cross-Layer Module Loaders (Zero Static `database` / `mcp` AST Imports)
# =============================================================================


@lru_cache(maxsize=1)
def _load_mcp_live_modules() -> tuple[Any, Any, Any]:
    scoping_mod = importlib.import_module("mcp.scoping")
    auth_mod = importlib.import_module("mcp.auth")
    errors_mod = importlib.import_module("mcp.errors")
    return scoping_mod, auth_mod, errors_mod


@lru_cache(maxsize=1)
def _load_s132_live_modules() -> tuple[Any, Any, bytes, bytes, bytes]:
    approvals_mod = importlib.import_module("kanban.custom_fields.approvals")
    manifest_mod = importlib.import_module("kanban.custom_fields.manifest")
    pepper = b"S" * 32
    clean_manifest = bytes(
        manifest_mod.compute_field_manifest_sha256(
            script_source="def compute(issue):\n    return 1\n",
            output_format="number",
            output_format_metadata={},
            tier="A",
            target_scope="PROJECT",
            credential_mode="INVOKING_USER",
            egress_allowlist=[],
            wasm_module_sha256=None,
        )
    )
    tampered_manifest = bytes(
        manifest_mod.compute_field_manifest_sha256(
            script_source="def compute(issue):\n    return 999\n",
            output_format="number",
            output_format_metadata={},
            tier="A",
            target_scope="PROJECT",
            credential_mode="INVOKING_USER",
            egress_allowlist=[],
            wasm_module_sha256=None,
        )
    )
    return approvals_mod, manifest_mod, pepper, clean_manifest, tampered_manifest


@lru_cache(maxsize=1)
def _load_script_depth_middleware() -> tuple[Any, Any]:
    from kanban.api.middleware.script_depth import (  # noqa: PLC0415
        ScriptDepthGuardMiddleware,
        evaluate_script_depth_headers,
    )

    async def _ok_app(scope: Any, receive: Any, send: Any) -> None:  # noqa: ANN401
        del scope, receive
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return ScriptDepthGuardMiddleware(_ok_app), evaluate_script_depth_headers


@lru_cache(maxsize=1)
def _load_dsn_and_secret_fixtures() -> tuple[ModuleType, dict[str, Path]]:
    dsn_mod = importlib.import_module("database.dsn")
    root = Path(tempfile.mkdtemp(prefix="kb-drt-dsn-"))
    root.chmod(0o700)

    def _cleanup() -> None:
        shutil.rmtree(root, ignore_errors=True)

    atexit.register(_cleanup)

    valid_file = root / "valid_secret"
    valid_file.write_bytes(b"s3cr3t_db_pw_value\n")
    valid_file.chmod(0o600)

    mode644_file = root / "mode644_secret"
    mode644_file.write_bytes(b"world_readable_pw\n")
    mode644_file.chmod(0o644)

    empty_file = root / "empty_secret"
    empty_file.write_bytes(b"\r\n")
    empty_file.chmod(0o600)

    nul_file = root / "nul_secret"
    nul_file.write_bytes(b"bad\x00pw\n")
    nul_file.chmod(0o600)

    multiline_file = root / "multiline_secret"
    multiline_file.write_bytes(b"line1\nline2\n")
    multiline_file.chmod(0o600)

    nel_file = root / "nel_secret"
    nel_file.write_bytes("line1\x85line2\n".encode())
    nel_file.chmod(0o600)

    lsep_file = root / "lsep_secret"
    lsep_file.write_bytes("line1\u2028line2\n".encode())
    lsep_file.chmod(0o600)

    psep_file = root / "psep_secret"
    psep_file.write_bytes("line1\u2029line2\n".encode())
    psep_file.chmod(0o600)

    oversize_file = root / "oversize_secret"
    oversize_file.write_bytes(b"x" * (int(dsn_mod.MAX_SECRET_FILE_BYTES) + 16))
    oversize_file.chmod(0o600)

    symlink_file = root / "symlink_secret"
    symlink_file.symlink_to(valid_file)

    paths = {
        "valid": valid_file,
        "mode644": mode644_file,
        "empty": empty_file,
        "nul": nul_file,
        "multiline": multiline_file,
        "nel": nel_file,
        "lsep": lsep_file,
        "psep": psep_file,
        "oversize": oversize_file,
        "symlink": symlink_file,
        "missing": root / "nonexistent_secret",
    }
    return dsn_mod, paths


@lru_cache(maxsize=1)
def _load_proof_module() -> ModuleType:
    return importlib.import_module("kanban.issues.proof")


def _drive_sync_coroutine(coro: Any) -> Any:  # noqa: ANN401
    """Drive a non-yielding pure in-memory ASGI coroutine synchronously without event-loop I/O."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    finally:
        coro.close()
    msg = "Coroutine yielded unexpectedly during synchronous ASGI probe"
    raise RuntimeError(msg)


# =============================================================================
# 8 Canonical Live DRT Oracles
# =============================================================================


def _oracle_cidr_allows_ip(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    has_cidr = bool(vec[0])
    ip_kind = vec[1]
    # 0=None, 1="", 2="   ", 3="not-an-ip", 4="192.168.1.9", 5="2001:db8:99::/64",
    # 6="10.42.1.7", 7="2001:db8::cafe", 8="2001:db8::/64"
    raw_ips: tuple[str | None, ...] = (
        None,
        "",
        "   ",
        "not-an-ip",
        "192.168.1.9",
        "2001:db9:99::/64",
        "10.42.1.7",
        "2001:db8::cafe",
        "2001:db8::/64",
    )
    raw_ip = raw_ips[ip_kind]
    boundary = CredentialBoundary(allowed_cidrs=("10.0.0.0/8", "2001:db8::/32") if has_cidr else ())
    live_allowed = boundary.allows_ip(raw_ip)

    env: dict[str, AssignmentValue] = {
        "has_cidr": has_cidr,
        "ip_present": ip_kind >= 3,  # noqa: PLR2004
        "ip_valid": ip_kind >= 4,  # noqa: PLR2004
        "ip_matches": ip_kind >= 6,  # noqa: PLR2004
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
    if scope_idx < len(_SCOPE_KEYS):
        scopes_tuple: tuple[str, ...] = (_SCOPE_KEYS[scope_idx],)
    elif scope_idx == len(_SCOPE_KEYS):
        scopes_tuple = ("unknown:scope",)
    else:
        scopes_tuple = ()
    tok_mask = int(parse_token_scope_mask(scopes_tuple))
    human_active = bool(h_active_i)
    is_obo = bool(is_obo_i)
    agent_active = bool(a_active_i)

    proj_set = frozenset(_CANONICAL_UUIDS[i] for i in range(4) if (allow_mask >> i) & 1)
    boundary = CredentialBoundary(
        scope_tier="project",
        workspace_allowlist=frozenset({_CANONICAL_UUIDS[0]}),
        project_allowlist=proj_set,
        capability_mask=b_mask,
    )
    target_proj = _CANONICAL_UUIDS[proj_idx]
    ws_allowed = boundary.allows_workspace(_CANONICAL_UUIDS[0])
    proj_allowed = ws_allowed and boundary.allows_project(target_proj)

    if not human_active or (is_obo and not agent_active) or tok_mask == 0:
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


def _eval_live_mcp_project_requests(  # noqa: PLR0913
    scoping_mod: ModuleType,
    errors_mod: ModuleType,
    auth_ctx: object,
    *,
    req_indices: list[int],
    req_ws_slug: str,
    req_ws_uuid: uuid.UUID,
    proj_keys: tuple[str, ...],
) -> tuple[bool, tuple[int, ...]]:
    intersect_fn = scoping_mod.intersect_key_and_connection_scope
    parse_fn = scoping_mod.parse_connection_scope
    conn_cls = scoping_mod.ConnectionScope
    mode_enum = scoping_mod.ScopeMode
    mcp_err_cls = errors_mod.KbMcpError

    narrowed_indices: list[int] = []
    for idx in req_indices:
        try:
            parsed_proj = parse_fn(f"/mcp/agent/w/{req_ws_slug}/p/{proj_keys[idx]}")
            req_scope = conn_cls(
                mode=parsed_proj.mode,
                workspace_slug=parsed_proj.workspace_slug,
                workspace_id=str(req_ws_uuid),
                project_key=parsed_proj.project_key,
            )
            narrowed = intersect_fn(auth_ctx, req_scope)
        except mcp_err_cls:
            return False, ()
        if narrowed.mode != mode_enum.PROJECT or narrowed.project_key not in proj_keys:
            return False, ()
        narrowed_indices.append(proj_keys.index(narrowed.project_key))
    return True, tuple(sorted(set(narrowed_indices)))


def _eval_live_mcp_connection_scope(  # noqa: PLR0913
    scoping_mod: ModuleType,
    errors_mod: ModuleType,
    auth_ctx: object,
    *,
    is_multi_global: bool,
    req_indices: list[int],
    req_ws_slug: str,
    req_ws_uuid: uuid.UUID,
    proj_keys: tuple[str, ...],
) -> tuple[bool, tuple[int, ...]]:
    intersect_fn = scoping_mod.intersect_key_and_connection_scope
    parse_fn = scoping_mod.parse_connection_scope
    conn_cls = scoping_mod.ConnectionScope
    mode_enum = scoping_mod.ScopeMode
    mcp_err_cls = errors_mod.KbMcpError

    if is_multi_global:
        try:
            intersect_fn(auth_ctx, parse_fn("/mcp/agent"))
        except mcp_err_cls:
            return False, ()
        return True, (0, 1, 2, 3)

    if req_indices:
        return _eval_live_mcp_project_requests(
            scoping_mod,
            errors_mod,
            auth_ctx,
            req_indices=req_indices,
            req_ws_slug=req_ws_slug,
            req_ws_uuid=req_ws_uuid,
            proj_keys=proj_keys,
        )

    parsed_ws = parse_fn(f"/mcp/agent/w/{req_ws_slug}")
    ws_scope = conn_cls(
        mode=parsed_ws.mode,
        workspace_slug=parsed_ws.workspace_slug,
        workspace_id=str(req_ws_uuid),
    )
    try:
        narrowed_ws = intersect_fn(auth_ctx, ws_scope)
    except mcp_err_cls:
        return False, ()
    return narrowed_ws.mode == mode_enum.WORKSPACE, ()


def _oracle_mcp_connection_scope(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    scoping_mod, auth_mod, errors_mod = _load_mcp_live_modules()
    proj_keys = ("P0", "P1", "P2", "P3")
    ws_slugs = ("ws0", "ws1", "ws2", "ws3")
    digest = hashlib.sha256(b"kb-drt-live-mcp-scope").digest()

    key_proj_mask, req_proj_mask, key_ws_idx, req_ws_idx, ws_pinned_i, global_req_i = vec
    key_projs = [proj_keys[i] for i in range(4) if (key_proj_mask >> i) & 1]
    req_indices = [i for i in range(4) if (req_proj_mask >> i) & 1]
    ws_pinned = bool(ws_pinned_i)
    is_multi_global = bool(global_req_i) and len(key_projs) > 1

    has_proj_scope = bool(key_projs or req_indices)
    tier = "project" if has_proj_scope else ("workspace" if ws_pinned else "global")
    ws_allow = (
        frozenset({_CANONICAL_UUIDS[key_ws_idx]}) if ws_pinned else frozenset(_CANONICAL_UUIDS)
    )
    boundary = CredentialBoundary(
        scope_tier=tier,
        surface="agent",
        workspace_allowlist=ws_allow,
        project_key_allowlist=frozenset(key_projs),
    )
    auth_ctx = auth_mod.McpAuthContext(
        token="kb_agt_drt_scope_probe",  # noqa: S106
        token_sha256=digest,
        surface=auth_mod.Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        workspace_id=str(_CANONICAL_UUIDS[key_ws_idx]) if ws_pinned else None,
        workspace_slug=ws_slugs[key_ws_idx] if ws_pinned else None,
        scope_tier=tier,
        allowed_project_keys=key_projs if has_proj_scope else None,
        credential_boundary=boundary,
    )

    accepted, eff_tuple = _eval_live_mcp_connection_scope(
        scoping_mod,
        errors_mod,
        auth_ctx,
        is_multi_global=is_multi_global,
        req_indices=req_indices,
        req_ws_slug=ws_slugs[req_ws_idx] if ws_pinned else str(_CANONICAL_UUIDS[req_ws_idx]),
        req_ws_uuid=_CANONICAL_UUIDS[req_ws_idx],
        proj_keys=proj_keys,
    )

    env: dict[str, AssignmentValue] = {
        "key_projects": tuple(i for i in range(4) if (key_proj_mask >> i) & 1),
        "req_projects": tuple(req_indices),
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

    scoping_mod, _auth_mod, errors_mod = _load_mcp_live_modules()
    tool_names = tuple(sorted(TOOL_REQUIRED_CAPABILITIES))

    surf_idx, path_idx, method_idx, tool_idx, bnd_mask = vec
    surfaces = ("admin", "agent", "docs")
    paths = (
        "/api/v1/admin/users",
        "/api/v1/admin/system-settings",
        "/api/v1/docs/1",
        "/api/v1/pages/1",
        "/api/v1/stickies/1",
        "/api/v1/issues/1",
    )
    methods = ("GET", "POST", "PUT", "PATCH", "DELETE")

    surf_val = surfaces[surf_idx]
    path_val = paths[path_idx]
    method_val = methods[method_idx]
    tool_name = tool_names[tool_idx % len(tool_names)]
    req_cap = int(get_required_tool_capability(tool_name))

    boundary = CredentialBoundary(surface=surf_val, capability_mask=bnd_mask)
    req_ok = True
    try:
        boundary.validate_request(_MockRequest(method_val, path_val))  # type: ignore[arg-type]
    except ProblemException:
        req_ok = False

    tool_ok = True
    try:
        scoping_mod.enforce_credential_boundary_on_tool_call(tool_name, {}, boundary)
    except errors_mod.KbMcpError:
        tool_ok = False

    permitted = req_ok and tool_ok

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
    middleware, _eval_hdrs = _load_script_depth_middleware()
    depth_val, dup_i, nondigit_i, path_idx = vec
    dup_hdr = bool(dup_i)
    nondigit_hdr = bool(nondigit_i)

    # Indices 0..1 are unprotected paths; indices 2..8 are protected script/transition/MCP paths
    candidate_paths = (
        "/api/v1/issues/KAN-1",
        "/healthz",
        "/mcp/agent",
        "//mcp/../mcp/docs",
        "/api/v1/issues/KAN-1/transitions",
        "/api/v1/issues/KAN-1/begin-work",
        "/api/v1/issues/KAN-1/complete-work",
        "/api/v1/issues/KAN-1/custom-fields/cf-1/execute",
        "/api/v1/projects/KAN/workflow-hooks/dry-run",
    )
    raw_path = candidate_paths[path_idx]
    targets_protected = path_idx >= 2  # noqa: PLR2004

    headers: list[tuple[bytes, bytes]] = []
    if nondigit_hdr:
        bad_hdr = b"\xff\xfe" if (depth_val % 2 == 1) else b"nan"
        headers.append((b"x-kanban-script-depth", bad_hdr))
    elif dup_hdr:
        headers.extend(
            [
                (b"x-kanban-script-depth", str(depth_val).encode("ascii")),
                (b"X-Kanban-Script-Depth", b"0"),
            ]
        )
    elif depth_val > 0:
        headers.append((b"x-kanban-script-depth", str(depth_val).encode("ascii")))

    sent_messages: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: dict[str, Any]) -> None:
        sent_messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": raw_path,
        "headers": headers,
    }
    _drive_sync_coroutine(middleware(scope, _receive, _send))
    status_code = next(
        (int(m["status"]) for m in sent_messages if m.get("type") == "http.response.start"),
        200,
    )
    live_blocked = status_code == 409  # noqa: PLR2004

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
    from kanban.api.problems import ProblemException  # noqa: PLC0415

    approvals_mod, _manifest_mod, pepper, clean_manifest, tampered_manifest = (
        _load_s132_live_modules()
    )

    sc_idx, md_idx, req_i, ap1_i, ap2_i, has_ap2_i, appr_i, hmac_i, man_i = vec
    scopes = ("PROJECT", "WORKSPACE", "SERVER")
    modes = ("INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP")
    sc_val = scopes[sc_idx]
    md_val = modes[md_idx]
    has_ap2 = bool(has_ap2_i)
    appr_ok = bool(appr_i)
    hmac_ok = bool(hmac_i)
    man_ok = bool(man_i)

    combo_valid = True
    req_tier: str | None = None
    cache_ok = False
    try:
        req_tier = approvals_mod.validate_escalation_tuple(sc_val, md_val)
        cache_ok, _ = approvals_mod.compute_cache_partition_key(
            sc_val,
            md_val,
            _CANONICAL_UUIDS[0],
            _CANONICAL_UUIDS[1],
            1,
            b"h" * 32,
        )
    except ProblemException:
        combo_valid = False

    req_uuid = _CANONICAL_UUIDS[req_i]
    ap1_uuid = _CANONICAL_UUIDS[ap1_i]
    ap2_uuid = _CANONICAL_UUIDS[ap2_i] if has_ap2 else None
    sod_ok, _ = evaluate_s132_principal_separation(
        req_tier,
        requester_id=req_uuid,
        primary_approver_id=ap1_uuid,
        secondary_approver_id=ap2_uuid,
    )

    live_manifest = clean_manifest if man_ok else tampered_manifest
    manifest_matches = hmac.compare_digest(live_manifest, clean_manifest)
    expected_sig = bytes(
        approvals_mod.compute_approval_signature_hmac(
            _CANONICAL_UUIDS[0],
            clean_manifest,
            sc_val,
            md_val,
            ap1_uuid,
            ap2_uuid,
            pepper,
        )
    )
    presented_sig = expected_sig if hmac_ok else (b"\x00" * 32)
    sig_matches = hmac.compare_digest(presented_sig, expected_sig)

    if not combo_valid:
        authorized = False
    elif req_tier is None:
        authorized = True
    else:
        authorized = appr_ok and manifest_matches and sig_matches and sod_ok

    env: dict[str, AssignmentValue] = {
        "target_scope": sc_val,
        "cred_mode": md_val,
        "requester": f"e{req_i}",
        "approver_1": f"e{ap1_i}",
        "approver_2": f"e{ap2_i}",
        "has_approver_2": has_ap2,
        "approval_ok": appr_ok,
        "hmac_ok_s132": sig_matches,
        "manifest_ok": manifest_matches,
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
        lease_holder_id=_CANONICAL_UUIDS[holder_i],
        caller_id=_CANONICAL_UUIDS[caller_i],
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


# =============================================================================
# 5 Extended Live Module DRT Oracles (attenuation, witness, receipts, dsn, proof)
# =============================================================================


def _oracle_amep_attenuation_chain(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    """Exercise live `verify_attenuation_chain` across valid and adversarial 3-hop chains."""
    (
        root_mask,
        mid_mask,
        eph_kind,
        active_mask,
        depth_mode,
        ttl_mode,
        calls_mode,
        ws_widen_i,
    ) = vec
    now_ns = 10_000_000_000_000
    p_id = _CANONICAL_UUIDS[0]
    ws_0 = _CANONICAL_UUIDS[1]
    ws_1 = _CANONICAL_UUIDS[2]
    proj_0 = _CANONICAL_UUIDS[3]

    root_active = bool(active_mask & 1)
    mid_active = bool(active_mask & 2)
    leaf_active = bool(active_mask & 4)

    eph_cap_mask = int(Capability.VIEW) if eph_kind == 0 else (int(Capability.VIEW) | 4)
    eph_tools = (
        frozenset({"read_ticket", "search_tickets"})
        if eph_kind != 2  # noqa: PLR2004
        else frozenset({"create_ticket"})
    )
    mid_depth = 1 if depth_mode == 0 else (2 if depth_mode == 1 else MAX_DELEGATION_DEPTH + 1)
    leaf_depth = 2 if depth_mode == 0 else mid_depth + 1
    root_max = MAX_DELEGATION_DEPTH if depth_mode != 2 else 1  # noqa: PLR2004

    root_exp = now_ns + MAX_EPHEMERAL_TTL_NS
    mid_exp = root_exp if ttl_mode != 1 else (root_exp + 1_000_000_000)
    if ttl_mode == 2:  # noqa: PLR2004
        leaf_exp = now_ns - 1
    elif ttl_mode == 3:  # noqa: PLR2004
        leaf_exp = now_ns + MAX_EPHEMERAL_TTL_NS + 1_000_000_000
    else:
        leaf_exp = min(mid_exp, now_ns + (MAX_EPHEMERAL_TTL_NS // 2))

    rem_calls = 10 if calls_mode == 0 else (MAX_EPHEMERAL_CALLS + 1 if calls_mode == 1 else -1)
    root_ws = frozenset({ws_0})
    mid_ws = frozenset({ws_0, ws_1}) if bool(ws_widen_i) else frozenset({ws_0})

    steps = (
        DelegationStep(
            step_kind="session",
            credential_id=_CANONICAL_UUIDS[0],
            token_fingerprint_12=fingerprint_token_12("drt-root-sess"),
            principal_id=p_id,
            workspace_allowlist=root_ws,
            project_allowlist=frozenset({proj_0}),
            capability_mask=root_mask,
            expires_at_mono_ns=root_exp,
            issued_at_mono_ns=now_ns,
            depth=0,
            max_depth=root_max,
            active=root_active,
            surface="agent",
        ),
        DelegationStep(
            step_kind="mcp_api_key",
            credential_id=_CANONICAL_UUIDS[1],
            token_fingerprint_12=fingerprint_token_12("drt-mid-key"),
            principal_id=p_id,
            workspace_allowlist=mid_ws,
            project_allowlist=frozenset({proj_0}),
            capability_mask=mid_mask,
            allowed_tools=frozenset({"read_ticket", "search_tickets", "create_ticket"}),
            expires_at_mono_ns=mid_exp,
            issued_at_mono_ns=now_ns,
            depth=mid_depth,
            max_depth=root_max,
            active=mid_active,
            surface="agent",
        ),
        DelegationStep(
            step_kind="ephemeral_token",
            credential_id=_CANONICAL_UUIDS[2],
            token_fingerprint_12=fingerprint_token_12("drt-leaf-eph"),
            principal_id=p_id,
            workspace_allowlist=frozenset({ws_0}),
            project_allowlist=frozenset({proj_0}),
            capability_mask=eph_cap_mask,
            allowed_tools=eph_tools,
            remaining_calls=rem_calls,
            expires_at_mono_ns=leaf_exp,
            issued_at_mono_ns=now_ns,
            depth=leaf_depth,
            max_depth=root_max,
            active=leaf_active,
            surface="agent",
        ),
    )

    accepted = False
    revoked_raised = False
    try:
        w = verify_attenuation_chain(
            steps,
            now_mono_ns=now_ns,
            workspace_id=ws_0,
            rls_tx_epoch=7,
            request_id="drt-amep-req",
        )
        w.verify_integrity()
        accepted = True
    except DelegationRevokedError:
        revoked_raised = True
    except DelegationAttenuationError:
        accepted = False

    all_active = root_active and mid_active and leaf_active
    masks_narrow = (
        (mid_mask & ~root_mask) == 0
        and (eph_cap_mask & ~mid_mask) == 0
        and eph_cap_mask == int(Capability.VIEW)
    )
    hops_narrow_ok = (
        masks_narrow
        and eph_kind == 0
        and depth_mode == 0
        and ttl_mode == 0
        and calls_mode == 0
        and not bool(ws_widen_i)
    )
    structural_ok = all_active and hops_narrow_ok

    env: dict[str, AssignmentValue] = {
        "amep_all_active": all_active,
        "amep_hops_narrow_ok": hops_narrow_ok,
        "amep_structural_ok": structural_ok,
        "amep_revoked_raised": revoked_raised,
        "amep_chain_accepted": accepted,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_gdp_lemma_witness(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    """Exercise live `LemmaWitness.assert_bound`, integrity sealing, and `combine_witnesses`."""
    mask_val, req_mask, p_match_i, ws_match_i, epoch_mode, ttl_expired_i, req_id_match_i = vec
    now_ns = 20_000_000_000_000
    p0 = _CANONICAL_UUIDS[0]
    p1 = _CANONICAL_UUIDS[1]
    ws0 = _CANONICAL_UUIDS[2]
    obj0 = _CANONICAL_UUIDS[3]

    witness = _mint_witness(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        principal_id=p0,
        agent_principal_id=p1,
        workspace_id=ws0,
        object_id=obj0,
        capability_mask=mask_val,
        fencing_token=11,
        rls_tx_epoch=42,
        request_id="req-witness-42",
        issued_at_mono_ns=now_ns,
        ttl_ns=DEFAULT_WITNESS_TTL_NS,
    )

    check_now = now_ns + DEFAULT_WITNESS_TTL_NS + 1 if bool(ttl_expired_i) else now_ns + 1000
    sess = (
        _FakeWitnessSession(42, in_tx=True)
        if epoch_mode == 0
        else (
            _FakeWitnessSession(99, in_tx=True)
            if epoch_mode == 1
            else _FakeWitnessSession(42, in_tx=False)
        )
    )

    bound_ok = False
    try:
        witness.assert_bound(
            principal_id=p0 if bool(p_match_i) else p1,
            agent_principal_id=p1,
            require_agent_match=True,
            workspace_id=ws0 if bool(ws_match_i) else p0,
            object_id=obj0,
            required_mask=req_mask,
            expected_fencing_token=11,
            session=sess,
            request_id="req-witness-42" if bool(req_id_match_i) else "req-other",
            now_mono_ns=check_now,
        )
        w2 = _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=p0,
            agent_principal_id=p1,
            workspace_id=ws0,
            object_id=obj0,
            capability_mask=int(Capability.ADMIN),
            fencing_token=11,
            rls_tx_epoch=42,
            request_id="req-witness-42",
            issued_at_mono_ns=now_ns,
            ttl_ns=DEFAULT_WITNESS_TTL_NS,
        )
        conj = combine_witnesses(witness, w2, now_mono_ns=now_ns + 500)
        conj.verify_integrity()
        bound_ok = True
    except (WitnessBindingError, WitnessForgeryError):
        bound_ok = False

    expected_ok = (
        bool(p_match_i)
        and bool(ws_match_i)
        and epoch_mode == 0
        and not bool(ttl_expired_i)
        and bool(req_id_match_i)
        and (mask_val & req_mask) == req_mask
    )

    env: dict[str, AssignmentValue] = {
        "witness_expected_ok": expected_ok,
        "witness_bound_ok": bound_ok,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_lemma_proof_receipt(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    """Exercise live `build_lemma_proof_receipt` and `verify_lemma_proof_receipt`."""
    surrogate_i, tamper_mode, ws_mismatch_i, key_mismatch_i, oversize_i = vec
    kek_a = b"A" * 32
    kek_b = b"B" * 32
    ws_a = str(_CANONICAL_UUIDS[0])
    ws_b = str(_CANONICAL_UUIDS[1])

    req_id = (
        "req-\ud800-bad" if bool(surrogate_i) else ("r" * 5000 if bool(oversize_i) else "req-1")
    )
    built_ok = False
    verified_ok = False
    try:
        receipt = build_lemma_proof_receipt(
            theorem_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
            discharged_lemmas=("LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",),
            spec_tree_sha256="a" * 64,
            verdict="PROVEN",
            failed_lemma=None,
            request_id=req_id,
            principal_id=_CANONICAL_UUIDS[2],
            workspace_id=ws_a,
            capability_mask=int(Capability.VIEW),
            capabilities=("VIEW",),
            credential_fingerprint_12=fingerprint_token_12("drt-receipt-cred"),
            master_kek=kek_a,
            master_kek_kid="kid-1",
            verdict_nonce="nonce-secret-98765",
        )
        built_ok = True
        payload = receipt.to_dict()
        if tamper_mode == 1:
            payload["verdict"] = "UNVERIFIED"
        elif tamper_mode == 2:  # noqa: PLR2004
            payload["request_id"] = "kb_agt_" + ("z" * 24)
        verified_ok = verify_lemma_proof_receipt(
            payload,
            master_kek=kek_b if bool(key_mismatch_i) else kek_a,
            expected_workspace_id=ws_b if bool(ws_mismatch_i) else ws_a,
        )
    except ReceiptValidationError:
        built_ok = False
        verified_ok = False

    build_inputs_valid = (not bool(surrogate_i)) and (not bool(oversize_i))
    verify_inputs_valid = (
        build_inputs_valid
        and tamper_mode == 0
        and not bool(ws_mismatch_i)
        and not bool(key_mismatch_i)
    )

    env: dict[str, AssignmentValue] = {
        "receipt_build_inputs_valid": build_inputs_valid,
        "receipt_built_ok": built_ok,
        "receipt_verify_inputs_valid": verify_inputs_valid,
        "receipt_verified_ok": verified_ok,
    }
    return env, _eval_lemma_holds(spec, env)


def _oracle_dsn_secret_and_host(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    """Exercise live `database.dsn` secret-file permissions, symlinks, and host/port guards."""
    dsn_mod, secret_paths = _load_dsn_and_secret_fixtures()
    file_kind, host_kind, port_kind = vec

    file_keys = (
        "valid",
        "mode644",
        "empty",
        "nul",
        "multiline",
        "nel",
        "lsep",
        "psep",
        "oversize",
        "symlink",
        "missing",
    )
    hosts = (
        "db.internal.example",
        "127.0.0.1",
        "bad\ncontrol.example",
        "bad\x85c1.example",
        "evil@host/path",
        "db.internal.example:5432",
        "fe80::1%eth0",
    )
    ports = (5432, 0, 70000)

    target_path = secret_paths[file_keys[file_kind]]
    host_val = hosts[host_kind]
    port_val = ports[port_kind]

    dsn_ok = False
    try:
        pw = dsn_mod.read_secret_file(target_path, label="DRT_DB_PASSWORD_FILE", single_line=True)
        rendered = dsn_mod.build_asyncpg_tcp_dsn(
            "kanban",
            username="kanban_app",
            host=host_val,
            port=port_val,
            password=pw,
        )
        dsn_ok = rendered.startswith("postgresql+asyncpg://")
    except (dsn_mod.SecretFileError, ValueError):
        dsn_ok = False

    inputs_valid = file_kind == 0 and host_kind in (0, 1) and port_kind == 0

    env: dict[str, AssignmentValue] = {
        "dsn_inputs_valid": inputs_valid,
        "dsn_accepted": dsn_ok,
    }
    return env, _eval_lemma_holds(spec, env)


_VALID_RC_REPORT_TEMPLATE: Final[str] = """# Integration Agent Reality-Based Report

## Reality Check Validation
- Inspected diff and git manifest.

## Complete System Evidence
- Reviewed unit-test-results.txt and build-check.txt.

## Integration Testing Results
- Executed pytest -W error across all affected suites.

## Comprehensive Issue Assessment
- Verified zero regressions across tenant boundaries.

## Realistic Quality Certification
- Grade: {grade}

## Deployment Readiness Assessment
- Verdict: {verdict_line}
"""


def _oracle_verification_proof_validation(
    spec: LemmaSpec, vec: DrtVector
) -> tuple[dict[str, AssignmentValue], bool]:
    """Exercise live `kanban.issues.proof` path hydration, URL checks, and RC report parser."""
    proof_mod = _load_proof_module()
    path_kind, url_kind, report_kind = vec

    artifact_samples = (
        "unit-test-results.txt",
        "../secrets.txt",
        "docs/qa/OTHER-9/unit-test-results.txt",
        "bad//double.txt",
        "surrogate-\ud800.txt",
    )
    url_samples = (
        "https://ci.example.com/actions/runs/12345",
        "http://ci.example.com/actions/runs/12345",
        "https://usr@ci.example.com/runs/1",
        "https://ci.example.com/runs/1[markdown]",
    )
    report_samples = (
        _VALID_RC_REPORT_TEMPLATE.format(grade="A", verdict_line="READY"),
        _VALID_RC_REPORT_TEMPLATE.format(grade="C", verdict_line="READY"),
        _VALID_RC_REPORT_TEMPLATE.format(grade="A", verdict_line="READY but NEEDS_WORK"),
        _VALID_RC_REPORT_TEMPLATE.format(grade="A", verdict_line="NOT READY"),
        _VALID_RC_REPORT_TEMPLATE.format(grade="A", verdict_line="READY FAIL-GATE"),
        (
            "# Integration Agent Reality-Based Report\n\n"
            "## Reality Check Validation\n- Checked.\n\n"
            "````markdown\n"
            "## Complete System Evidence\n- Trapped inside 4-backtick fence.\n"
            "```\n"
            "## Integration Testing Results\n- Passed.\n\n"
            "## Comprehensive Issue Assessment\n- None.\n\n"
            "## Realistic Quality Certification\n- Grade: A\n\n"
            "## Deployment Readiness Assessment\n- Verdict: READY\n"
        ),
        "# Wrong Header\n\n## Reality Check Validation\n- Body\n",
        _VALID_RC_REPORT_TEMPLATE.format(grade="A", verdict_line="READY \ud800"),
    )

    proof_ok = False
    try:
        hydrated = proof_mod.hydrate_verification_proof(
            {
                "artifacts": [artifact_samples[path_kind]],
                "ci_run_url": url_samples[url_kind],
                "reality_checker": {"verdict": "READY", "grade": "A"},
            },
            "KAN-912",
        )
        parsed = proof_mod.VerificationProof.model_validate(hydrated)
        proof_mod.validate_proof_ticket_key(parsed, "KAN-912")
        proof_mod.validate_reality_checker_report(
            report_samples[report_kind],
            require_ready=True,
        )
        proof_ok = True
    except (ValueError, TypeError):
        proof_ok = False

    inputs_valid = path_kind == 0 and url_kind == 0 and report_kind == 0

    env: dict[str, AssignmentValue] = {
        "proof_inputs_valid": inputs_valid,
        "proof_accepted": proof_ok,
    }
    return env, _eval_lemma_holds(spec, env)


_BUILTIN_ORACLES: Final[dict[str, DrtOracleSpec]] = {
    "cidr_allows_ip": DrtOracleSpec("cidr_allows_ip", (1, 8), _oracle_cidr_allows_ip),
    "explicit_deny": DrtOracleSpec("explicit_deny", (255, 255, 255, 255), _oracle_explicit_deny),
    "obo_effective_caps": DrtOracleSpec(
        "obo_effective_caps",
        (255, 255, len(_SCOPE_KEYS) + 1, 255, 1, 1, 1, 3, 15),
        _oracle_obo_effective_caps,
    ),
    "mcp_connection_scope": DrtOracleSpec(
        "mcp_connection_scope", (15, 15, 3, 3, 1, 1), _oracle_mcp_connection_scope
    ),
    "mcp_surface_confinement": DrtOracleSpec(
        "mcp_surface_confinement",
        (2, 5, 4, max(0, len(_TOOL_NAMES) - 1), 255),
        _oracle_mcp_surface_confinement,
    ),
    "script_depth_guard": DrtOracleSpec(
        "script_depth_guard", (15, 1, 1, 8), _oracle_script_depth_guard
    ),
    "s132_escalation": DrtOracleSpec(
        "s132_escalation", (2, 2, 3, 3, 3, 1, 1, 1, 1), _oracle_s132_escalation
    ),
    "lease_fencing": DrtOracleSpec("lease_fencing", (255, 255, 1, 3, 3), _oracle_lease_fencing),
    "amep_attenuation_chain": DrtOracleSpec(
        "amep_attenuation_chain", (255, 255, 2, 7, 2, 3, 2, 1), _oracle_amep_attenuation_chain
    ),
    "gdp_lemma_witness": DrtOracleSpec(
        "gdp_lemma_witness", (255, 255, 1, 1, 2, 1, 1), _oracle_gdp_lemma_witness
    ),
    "lemma_proof_receipt": DrtOracleSpec(
        "lemma_proof_receipt", (1, 2, 1, 1, 1), _oracle_lemma_proof_receipt
    ),
    "dsn_secret_and_host": DrtOracleSpec(
        "dsn_secret_and_host", (10, 6, 2), _oracle_dsn_secret_and_host
    ),
    "verification_proof_validation": DrtOracleSpec(
        "verification_proof_validation", (4, 3, 7), _oracle_verification_proof_validation
    ),
}


def get_builtin_drt_oracles() -> dict[str, DrtOracleSpec]:
    """Return a copy of all registered builtin DRT oracle specifications."""
    return dict(_BUILTIN_ORACLES)


def build_extended_drt_specs() -> tuple[LemmaSpec, ...]:
    """Build QF_BV LemmaSpecs exercising the 5 extended Wave C2 live module DRT oracles."""
    amep_all_active = BoolVar("amep_all_active")
    amep_hops_narrow_ok = BoolVar("amep_hops_narrow_ok")
    amep_structural_ok = BoolVar("amep_structural_ok")
    amep_revoked_raised = BoolVar("amep_revoked_raised")
    amep_chain_accepted = BoolVar("amep_chain_accepted")
    spec_amep = LemmaSpec(
        lemma_id="DRT_EXT_AMEP_ATTENUATION_CHAIN",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="Live AMEP Multi-Hop Attenuation and Revocation Oracle",
        description="Live verify_attenuation_chain accepts iff all hops narrow and remain active.",
        assumptions=(
            SymIff(amep_chain_accepted, amep_structural_ok),
            SymImplies(
                sym_and(amep_hops_narrow_ok, SymNot(amep_all_active)),
                amep_revoked_raised,
            ),
        ),
        obligation=sym_and(
            SymImplies(amep_chain_accepted, sym_and(amep_all_active, amep_structural_ok)),
            SymImplies(SymNot(amep_all_active), SymNot(amep_chain_accepted)),
        ),
        drt_oracle_id="amep_attenuation_chain",
    )

    witness_expected_ok = BoolVar("witness_expected_ok")
    witness_bound_ok = BoolVar("witness_bound_ok")
    spec_witness = LemmaSpec(
        lemma_id="DRT_EXT_GDP_LEMMA_WITNESS",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBO_RBAC,
        title="Live GDP LemmaWitness Binding and Conjunction Oracle",
        description="Live LemmaWitness.assert_bound and combine_witnesses enforce seal and epoch.",
        assumptions=(SymIff(witness_bound_ok, witness_expected_ok),),
        obligation=SymImplies(SymNot(witness_expected_ok), SymNot(witness_bound_ok)),
        drt_oracle_id="gdp_lemma_witness",
    )

    receipt_build_inputs_valid = BoolVar("receipt_build_inputs_valid")
    receipt_built_ok = BoolVar("receipt_built_ok")
    receipt_verify_inputs_valid = BoolVar("receipt_verify_inputs_valid")
    receipt_verified_ok = BoolVar("receipt_verified_ok")
    spec_receipt = LemmaSpec(
        lemma_id="DRT_EXT_LEMMA_PROOF_RECEIPT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="Live LemmaProofReceipt Surrogate, Cap, Secret, and Keyed HMAC Oracle",
        description="Live receipt builder/verifier rejects surrogates, >4096B, and HMAC tamper.",
        assumptions=(
            SymIff(receipt_built_ok, receipt_build_inputs_valid),
            SymIff(receipt_verified_ok, receipt_verify_inputs_valid),
        ),
        obligation=sym_and(
            SymImplies(SymNot(receipt_build_inputs_valid), SymNot(receipt_built_ok)),
            SymImplies(SymNot(receipt_verify_inputs_valid), SymNot(receipt_verified_ok)),
        ),
        drt_oracle_id="lemma_proof_receipt",
    )

    dsn_inputs_valid = BoolVar("dsn_inputs_valid")
    dsn_accepted = BoolVar("dsn_accepted")
    spec_dsn = LemmaSpec(
        lemma_id="DRT_EXT_DSN_SECRET_AND_HOST",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Live DSN Secret-File O_NOFOLLOW/0600 and Host/Port Validation Oracle",
        description="Live database.dsn rejects symlinks, 0644, NUL/multiline, and hostile hosts.",
        assumptions=(SymIff(dsn_accepted, dsn_inputs_valid),),
        obligation=SymImplies(SymNot(dsn_inputs_valid), SymNot(dsn_accepted)),
        drt_oracle_id="dsn_secret_and_host",
    )

    proof_inputs_valid = BoolVar("proof_inputs_valid")
    proof_accepted = BoolVar("proof_accepted")
    spec_proof = LemmaSpec(
        lemma_id="DRT_EXT_VERIFICATION_PROOF_VALIDATION",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Live VerificationProof Path Containment and Reality-Checker Report Oracle",
        description=(
            "Live kanban.issues.proof rejects traversal, foreign keys, and RC contradictions."
        ),
        assumptions=(SymIff(proof_accepted, proof_inputs_valid),),
        obligation=SymImplies(SymNot(proof_inputs_valid), SymNot(proof_accepted)),
        drt_oracle_id="verification_proof_validation",
    )

    return (spec_dsn, spec_witness, spec_receipt, spec_proof, spec_amep)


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


def run_extended_drt_suite(
    dag: LemmaDAG | None = None,
    *,
    seed: int = DEFAULT_DRT_SEED,
    samples_per_lemma: int = DEFAULT_DRT_SAMPLES,
    oracle_overrides: Mapping[str, DrtOracleSpec] | None = None,
) -> DrtSuiteReport:
    """Run seeded DRT across canonical catalog oracles plus all 5 extended live module oracles."""
    from kanban.security.lemmas.catalog import get_canonical_lemma_specs  # noqa: PLC0415
    from kanban.security.lemmas.dag import LemmaDAG as _LemmaDAG  # noqa: PLC0415

    base_specs = (
        list(dag.topological_specs()) if dag is not None else list(get_canonical_lemma_specs())
    )
    covered_oracles = {s.drt_oracle_id for s in base_specs if s.drt_oracle_id is not None}
    existing_ids = {s.lemma_id for s in base_specs}
    extra_specs = [
        ext
        for ext in build_extended_drt_specs()
        if ext.drt_oracle_id not in covered_oracles and ext.lemma_id not in existing_ids
    ]
    combined_dag = _LemmaDAG((*base_specs, *extra_specs))
    return run_drt_suite(
        combined_dag,
        seed=seed,
        samples_per_lemma=samples_per_lemma,
        oracle_overrides=oracle_overrides,
    )
