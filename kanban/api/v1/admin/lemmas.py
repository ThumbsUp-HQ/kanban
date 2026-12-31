# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""AAL2-protected Admin Security Lemma REST endpoints (KAN-857).

Mounts under `/api/v1/admin/security/lemmas` with router-level `Depends(require_admin_aal2)`:
- `GET  /api/v1/admin/security/lemmas` (SERVER_ADMIN or WORKSPACE_ADMIN + AAL2; cached)
- `POST /api/v1/admin/security/lemmas/verify` (SERVER_ADMIN + fresh AAL2 only; live run + receipt)
- `GET  /api/v1/admin/security/lemmas/receipts` (SERVER_ADMIN or WORKSPACE_ADMIN + AAL2; FORCE RLS)
"""

from __future__ import annotations

import asyncio
import threading
import uuid  # noqa: TC003  # Required at runtime for FastAPI query param validation
import weakref
from datetime import UTC, datetime  # Required at runtime for Pydantic schema
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kanban.api.deps import PrincipalContext, ensure_verified_workspace_id, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.auth.mfa.policy import (
    build_read_only_admin_rls_context,
    has_read_only_admin_role,
    require_admin_aal2,
    require_server_admin_aal2,
    require_workspace_or_server_admin_aal2,
)
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.dag import CatalogProofReport, LemmaDAG
from kanban.security.lemmas.drt import (
    DEFAULT_DRT_SAMPLES,
    DEFAULT_DRT_SEED,
    DrtSuiteReport,
    run_drt_suite,
)
from kanban.security.lemmas.prover import FiniteDomainProver
from kanban.security.lemmas.receipts import (
    LemmaProofReceiptOut,
    build_lemma_proof_receipt,
    redact_sensitive_payload,
)
from kanban.security.lemmas.rls_prover import RlsEquivalenceReport, verify_rls_catalog_equivalence
from kanban.security.lemmas.smt2 import export_catalog_smt2, export_lemma_smt2
from kanban.security.lemmas.types import LemmaDomain, LemmaSpec, ProofVerdict
from kanban.services.activity import ActivityEventType
from kanban.services.lemma_receipts import list_workspace_lemma_receipts, record_lemma_receipt

__all__ = [
    "LemmaNodeOut",
    "LemmaReceiptsResponseOut",
    "LemmaReportOut",
    "LemmaReportSummaryOut",
    "LemmaVerifyRequest",
    "RlsEquivalenceSummaryOut",
    "get_cached_lemma_proof_snapshot",
    "router",
]

_VERIFY_MAX_CONCURRENT = 2
_VERIFY_ACQUIRE_TIMEOUT_S = 0.05
_MAX_PREDICATE_SUMMARY_LEN = 240
_VALID_VERDICTS: frozenset[str] = frozenset(v.value for v in ProofVerdict)

_cache_lock = threading.Lock()
_cached_snapshot: tuple[str, str, CatalogProofReport, DrtSuiteReport, datetime] | None = None

router = APIRouter(
    prefix="/admin/security/lemmas",
    tags=["admin-security-lemmas"],
    dependencies=[Depends(require_admin_aal2)],
)

WsOrServerAdmin = Annotated[PrincipalContext, Depends(require_workspace_or_server_admin_aal2)]
ServerAdmin = Annotated[PrincipalContext, Depends(require_server_admin_aal2)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


class LemmaReportSummaryOut(BaseModel):
    """Typed aggregate KPI counts for SecurityLemmaStudio and Diagnostics."""

    model_config = ConfigDict(extra="forbid")

    total_lemmas: int
    proven_count: int
    counterexample_count: int
    stale_dependency_count: int
    vacuous_assumptions_count: int
    complexity_exceeded_count: int
    by_tier: dict[str, int]
    by_domain: dict[str, int]
    canaries_killed: int
    canaries_total: int
    drt_executed: bool
    drt_oracles_checked: int
    drt_samples_total: int
    drt_mismatches_count: int


class RlsEquivalenceSummaryOut(BaseModel):
    """PostgreSQL RLS catalog/equivalence summary with WORKSPACE_ADMIN redaction."""

    model_config = ConfigDict(extra="forbid")

    executed: bool
    overall_verdict: Literal["PROVEN", "LEAK", "POSSIBLE", "UNKNOWN"]
    all_proven: bool
    counts: dict[str, int] = Field(default_factory=dict)
    equivalence_probes_executed: bool = False
    equivalence_probes_passed: int = 0
    equivalence_probes_total: int = 0
    violation_count: int = 0
    role_violation_count: int = 0
    secdef_violation_count: int = 0
    exposed_view_violation_count: int = 0
    violations: list[str] = Field(default_factory=list)
    role_violations: list[str] = Field(default_factory=list)
    secdef_violations: list[str] = Field(default_factory=list)
    exposed_view_violations: list[str] = Field(default_factory=list)
    table_findings: list[dict[str, Any]] = Field(default_factory=list)
    redacted: bool = False


class LemmaNodeOut(BaseModel):
    """Single security lemma DAG node and verification result."""

    model_config = ConfigDict(extra="forbid")

    lemma_id: str
    tier: str
    domain: str
    title: str
    description: str
    predicate_summary: str
    depends_on: list[str] = Field(default_factory=list)
    depended_on_by: list[str] = Field(default_factory=list)
    entrypoints: list[str] = Field(default_factory=list)
    assets: list[str] = Field(default_factory=list)
    verdict: str
    spec_sha256: str
    merkle_sha256: str
    complexity: dict[str, Any] = Field(default_factory=dict)
    drt: dict[str, Any] | None = None
    canaries_killed: int = 0
    canaries_total: int = 0
    stale_reasons: list[str] = Field(default_factory=list)
    counterexample: dict[str, Any] | None = None
    counterexample_redacted: bool = False


class LemmaReportOut(BaseModel):
    """Authoritative kb-lemma-report/v1 REST response envelope."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["kb-lemma-report/v1"] = "kb-lemma-report/v1"
    spec_tree_sha256: str
    reflected_constants_sha256: str
    all_proven: bool
    verified_at: datetime
    verification_mode: Literal["cached", "live"]
    total_duration_ms: float
    caller_can_reverify: bool
    summary: LemmaReportSummaryOut
    rls_equivalence_summary: RlsEquivalenceSummaryOut | None = None
    lemmas: list[LemmaNodeOut]
    receipt: LemmaProofReceiptOut | None = None
    smt2_bundle: dict[str, str] | None = None


class LemmaVerifyRequest(BaseModel):
    """Bounded payload for live SERVER_ADMIN formal verification execution."""

    model_config = ConfigDict(extra="forbid")

    lemma_ids: list[str] | None = Field(default=None, max_length=64)
    drt_samples_per_lemma: int = Field(default=DEFAULT_DRT_SAMPLES, ge=16, le=2000)
    complexity_permutations: int = Field(default=8, ge=1, le=16)
    include_rls: bool = True
    include_smt2: bool = False


class LemmaReceiptItemOut(BaseModel):
    """Hydrated activity_records entry wrapping a kb-lemma-receipt/v1 payload."""

    model_config = ConfigDict(extra="forbid")

    activity_id: uuid.UUID
    created_at: datetime
    event_type: str
    workspace_id: uuid.UUID
    object_id: uuid.UUID | None = None
    object_type: str | None = None
    canonical_key: str | None = None
    actor_principal_id: uuid.UUID | None = None
    actor_display_name: str | None = None
    integrity_verified: bool
    receipt: dict[str, Any]


class LemmaReceiptsResponseOut(BaseModel):
    """Authoritative kb-lemma-receipts/v1 paginated audit response."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["kb-lemma-receipts/v1"] = "kb-lemma-receipts/v1"
    count: int
    items: list[LemmaReceiptItemOut]


def _get_verify_semaphore(app_state: Any) -> asyncio.Semaphore:  # noqa: ANN401
    """Return the per-app, per-event-loop semaphore capping concurrent lemma verifications."""
    loop = asyncio.get_running_loop()
    loop_map: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = (
        getattr(app_state, "_lemma_verify_semaphores", None)
    )
    if loop_map is None:
        loop_map = weakref.WeakKeyDictionary()
        app_state._lemma_verify_semaphores = loop_map  # noqa: SLF001
    sem = loop_map.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_VERIFY_MAX_CONCURRENT)
        loop_map[loop] = sem
    return sem


def _clean_plain_text(text_val: str, *, max_len: int | None = None) -> str:
    """Normalize whitespace and strip Unicode em/en-dashes for plain ASCII API copy."""
    cleaned = " ".join(text_val.replace("\u2014", "-").replace("\u2013", "-").split())
    if max_len is not None and len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _predicate_summary(spec: LemmaSpec) -> str:
    """Build concise single-line predicate summary (<= 240 chars)."""
    base = f"assumptions={len(spec.assumptions)} -> obligation[{spec.domain.value}] ({spec.title})"
    return _clean_plain_text(base, max_len=_MAX_PREDICATE_SUMMARY_LEN)


def get_cached_lemma_proof_snapshot() -> tuple[CatalogProofReport, DrtSuiteReport, datetime]:
    """Return process-cached canonical (CatalogProofReport, DrtSuiteReport, verified_at)."""
    global _cached_snapshot  # noqa: PLW0603
    dag = build_canonical_lemma_dag()
    cache_key = (dag.catalog_merkle_root, dag.reflected_constants_sha256)
    with _cache_lock:
        if (
            _cached_snapshot is not None
            and _cached_snapshot[0] == cache_key[0]
            and _cached_snapshot[1] == cache_key[1]
        ):
            return _cached_snapshot[2], _cached_snapshot[3], _cached_snapshot[4]

        proof_report = dag.prove_all(
            prover=FiniteDomainProver(permutations=8), verify_canaries=True
        )
        drt_report = run_drt_suite(dag, seed=DEFAULT_DRT_SEED, samples_per_lemma=64)
        verified_at = datetime.now(UTC)
        _cached_snapshot = (cache_key[0], cache_key[1], proof_report, drt_report, verified_at)
        return proof_report, drt_report, verified_at


def _build_reverse_edges(dag: LemmaDAG) -> dict[str, list[str]]:
    reverse: dict[str, list[str]] = {s.lemma_id: [] for s in dag.topological_specs()}
    for spec in dag.topological_specs():
        for dep_id in spec.depends_on:
            reverse.setdefault(dep_id, []).append(spec.lemma_id)
    return {k: sorted(v) for k, v in reverse.items()}


def _dependency_closure(dag: LemmaDAG, requested_ids: list[str]) -> list[str]:
    needed: set[str] = set()
    stack = list(requested_ids)
    while stack:
        lid = stack.pop()
        if lid in needed:
            continue
        spec = dag.get(lid)
        needed.add(lid)
        stack.extend(spec.depends_on)
    return [s.lemma_id for s in dag.topological_specs() if s.lemma_id in needed]


def _serialize_rls_summary(
    rls_report: RlsEquivalenceReport | None,
    *,
    is_server_admin: bool,
) -> RlsEquivalenceSummaryOut:
    if rls_report is None:
        return RlsEquivalenceSummaryOut(
            executed=False,
            overall_verdict="UNKNOWN",
            all_proven=False,
            counts={},
        )

    role_v = list(rls_report.role_violations)
    secdef_v = list(rls_report.secdef_violations)
    view_v = list(rls_report.exposed_view_violations)
    non_proven_tables = [t.to_dict() for t in rls_report.tables if t.verdict.value != "PROVEN"]
    all_v = [*role_v, *secdef_v, *view_v]
    violation_count = len(all_v) + len(non_proven_tables)

    verdict_raw = rls_report.overall_verdict.value
    verdict_lit: Literal["PROVEN", "LEAK", "POSSIBLE", "UNKNOWN"]
    if verdict_raw == "PROVEN":
        verdict_lit = "PROVEN"
    elif verdict_raw == "LEAK":
        verdict_lit = "LEAK"
    elif verdict_raw == "POSSIBLE":
        verdict_lit = "POSSIBLE"
    else:
        verdict_lit = "UNKNOWN"

    if is_server_admin:
        return RlsEquivalenceSummaryOut(
            executed=True,
            overall_verdict=verdict_lit,
            all_proven=rls_report.all_proven,
            counts=dict(rls_report.counts),
            equivalence_probes_executed=rls_report.equivalence_probes_executed,
            equivalence_probes_passed=sum(1 for p in rls_report.equivalence_probes if p.passed),
            equivalence_probes_total=len(rls_report.equivalence_probes),
            violation_count=violation_count,
            role_violation_count=len(role_v),
            secdef_violation_count=len(secdef_v),
            exposed_view_violation_count=len(view_v),
            violations=all_v,
            role_violations=role_v,
            secdef_violations=secdef_v,
            exposed_view_violations=view_v,
            table_findings=non_proven_tables,
            redacted=False,
        )

    return RlsEquivalenceSummaryOut(
        executed=True,
        overall_verdict=verdict_lit,
        all_proven=rls_report.all_proven,
        counts=dict(rls_report.counts),
        equivalence_probes_executed=rls_report.equivalence_probes_executed,
        equivalence_probes_passed=sum(1 for p in rls_report.equivalence_probes if p.passed),
        equivalence_probes_total=len(rls_report.equivalence_probes),
        violation_count=violation_count,
        role_violation_count=len(role_v),
        secdef_violation_count=len(secdef_v),
        exposed_view_violation_count=len(view_v),
        violations=[],
        role_violations=[],
        secdef_violations=[],
        exposed_view_violations=[],
        table_findings=[],
        redacted=violation_count > 0,
    )


def _serialize_report(  # noqa: PLR0913
    *,
    dag: LemmaDAG,
    proof_report: CatalogProofReport,
    drt_report: DrtSuiteReport,
    rls_report: RlsEquivalenceReport | None,
    verified_at: datetime,
    verification_mode: Literal["cached", "live"],
    is_server_admin: bool,
    filter_ids: set[str] | None = None,
    receipt: LemmaProofReceiptOut | None = None,
    smt2_bundle: dict[str, str] | None = None,
) -> LemmaReportOut:
    reverse_edges = _build_reverse_edges(dag)
    drt_by_id = {res.lemma_id: res for res in drt_report.results}

    by_tier: dict[str, int] = {"sources": 0, "reuse": 0, "invariant": 0, "theorem": 0}
    by_domain: dict[str, int] = {}
    nodes: list[LemmaNodeOut] = []

    for res in proof_report.results:
        if filter_ids is not None and res.lemma_id not in filter_ids:
            continue
        spec = dag.get(res.lemma_id)
        by_tier[res.tier.value] = by_tier.get(res.tier.value, 0) + 1
        by_domain[res.domain.value] = by_domain.get(res.domain.value, 0) + 1

        ce_payload: dict[str, Any] | None = None
        ce_redacted = False
        if res.counterexample is not None:
            raw_ce = res.counterexample.to_dict()
            scrubbed_ce = redact_sensitive_payload(raw_ce)
            if is_server_admin:
                ce_payload = scrubbed_ce if isinstance(scrubbed_ce, dict) else None
            else:
                ce_redacted = True
                ce_payload = None

        drt_res = drt_by_id.get(res.lemma_id)
        drt_dict: dict[str, Any] | None = None
        if drt_res is not None:
            drt_dict = drt_res.to_dict()
            if not is_server_admin and drt_dict.get("mismatch") is not None:
                drt_dict["mismatch"] = {"redacted": True}

        nodes.append(
            LemmaNodeOut(
                lemma_id=res.lemma_id,
                tier=res.tier.value,
                domain=res.domain.value,
                title=_clean_plain_text(spec.title),
                description=_clean_plain_text(spec.description),
                predicate_summary=_predicate_summary(spec),
                depends_on=list(spec.depends_on),
                depended_on_by=reverse_edges.get(res.lemma_id, []),
                entrypoints=list(spec.entrypoints),
                assets=list(spec.assets),
                verdict=res.verdict.value,
                spec_sha256=res.spec_sha256,
                merkle_sha256=res.merkle_sha256,
                complexity=res.complexity.to_dict(),
                drt=drt_dict,
                canaries_killed=res.canaries_killed,
                canaries_total=res.canaries_total,
                stale_reasons=list(res.stale_reasons),
                counterexample=ce_payload,
                counterexample_redacted=ce_redacted,
            )
        )

    selected_results = [
        r for r in proof_report.results if filter_ids is None or r.lemma_id in filter_ids
    ]
    selected_drt = [d for d in drt_report.results if filter_ids is None or d.lemma_id in filter_ids]
    summary = LemmaReportSummaryOut(
        total_lemmas=len(selected_results),
        proven_count=sum(1 for r in selected_results if r.verdict == ProofVerdict.PROVEN),
        counterexample_count=sum(
            1 for r in selected_results if r.verdict == ProofVerdict.COUNTEREXAMPLE
        ),
        stale_dependency_count=sum(
            1 for r in selected_results if r.verdict == ProofVerdict.STALE_DEPENDENCY
        ),
        vacuous_assumptions_count=sum(
            1 for r in selected_results if r.verdict == ProofVerdict.VACUOUS_ASSUMPTIONS
        ),
        complexity_exceeded_count=sum(
            1 for r in selected_results if r.verdict == ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED
        ),
        by_tier=by_tier,
        by_domain=by_domain,
        canaries_killed=sum(r.canaries_killed for r in selected_results),
        canaries_total=sum(r.canaries_total for r in selected_results),
        drt_executed=len(selected_drt) > 0,
        drt_oracles_checked=len(selected_drt),
        drt_samples_total=sum(d.samples_checked for d in selected_drt),
        drt_mismatches_count=sum(1 for d in selected_drt if not d.passed),
    )

    rls_out = _serialize_rls_summary(rls_report, is_server_admin=is_server_admin)
    overall_proven = (
        proof_report.all_proven
        and drt_report.all_passed
        and (rls_report is None or rls_report.all_proven)
    )

    return LemmaReportOut(
        spec_tree_sha256=proof_report.catalog_merkle_root,
        reflected_constants_sha256=proof_report.reflected_constants_sha256,
        all_proven=overall_proven,
        verified_at=verified_at,
        verification_mode=verification_mode,
        total_duration_ms=round(proof_report.total_duration_ms + drt_report.duration_ms, 3),
        caller_can_reverify=is_server_admin,
        summary=summary,
        rls_equivalence_summary=rls_out,
        lemmas=nodes,
        receipt=receipt,
        smt2_bundle=smt2_bundle,
    )


async def _is_server_admin(
    session: AsyncSession,
    *,
    request: Request | None = None,
    caller: PrincipalContext | None = None,
) -> bool:
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
    if bool((await session.execute(stmt)).scalar_one()):
        return True
    if (
        request is not None
        and caller is not None
        and getattr(request.app.state, "session_factory", None) is not None
    ):
        return await has_read_only_admin_role(request, caller, allowed_roles=("SERVER_ADMIN",))
    return False


def _extract_app_key_material(request: Request) -> tuple[bytes | None, str | None]:
    km = getattr(request.app.state, "key_material", None)
    if km is None:
        return None, None
    kek = getattr(km, "master_kek", None)
    kid = getattr(km, "master_kek_kid", None)
    return (bytes(kek) if isinstance(kek, (bytes, bytearray)) else None), (
        str(kid) if kid is not None else None
    )


@router.get(
    "",
    response_model=LemmaReportOut,
    summary="Get cached formal security lemma DAG report",
)
async def get_admin_security_lemmas(
    caller: WsOrServerAdmin,
    session: Session,
    request: Request,
    response: Response,
) -> LemmaReportOut:
    """Return cached kb-lemma-report/v1 proof status with role-scoped RLS redaction."""
    response.headers["Cache-Control"] = "no-store"
    async with timing_floor(floor_ms=25.0):
        is_sa = await _is_server_admin(session, request=request, caller=caller)
        dag = build_canonical_lemma_dag()
        proof_report, drt_report, verified_at = await asyncio.to_thread(
            get_cached_lemma_proof_snapshot
        )
        rls_report = await verify_rls_catalog_equivalence(session, run_equivalence_probes=False)
        return _serialize_report(
            dag=dag,
            proof_report=proof_report,
            drt_report=drt_report,
            rls_report=rls_report,
            verified_at=verified_at,
            verification_mode="cached",
            is_server_admin=is_sa,
        )


def _summarize_closure_verdict(  # noqa: PLR0913
    eval_dag: LemmaDAG,
    proof_report: CatalogProofReport,
    drt_report: DrtSuiteReport,
    *,
    rls_failed: bool,
    rls_verdict_value: str | None = None,
    filter_ids: set[str] | None,
) -> tuple[list[str], str | None, str]:
    """Propagate proof/DRT/RLS failures transitively and preserve non-counterexample verdicts."""
    reverse_edges = _build_reverse_edges(eval_dag)
    tainted_ids: set[str] = {
        r.lemma_id for r in proof_report.results if r.verdict != ProofVerdict.PROVEN
    }
    tainted_ids.update(d.lemma_id for d in drt_report.results if not d.passed)
    if rls_failed:
        tainted_ids.update(
            s.lemma_id for s in eval_dag.topological_specs() if s.domain == LemmaDomain.POSTGRES_RLS
        )
    taint_queue = list(tainted_ids)
    while taint_queue:
        cur_id = taint_queue.pop()
        for child_id in reverse_edges.get(cur_id, ()):
            if child_id not in tainted_ids:
                tainted_ids.add(child_id)
                taint_queue.append(child_id)

    discharged = [
        r.lemma_id
        for r in proof_report.results
        if r.verdict == ProofVerdict.PROVEN
        and r.lemma_id not in tainted_ids
        and (filter_ids is None or r.lemma_id in filter_ids)
    ]
    first_failed_proof = next(
        (r for r in proof_report.results if r.verdict != ProofVerdict.PROVEN),
        None,
    )
    first_failed_drt = next(
        (d for d in drt_report.results if not d.passed),
        None,
    )
    if first_failed_proof is not None:
        return discharged, first_failed_proof.lemma_id, first_failed_proof.verdict.value
    if first_failed_drt is not None:
        return discharged, first_failed_drt.lemma_id, "COUNTEREXAMPLE"
    if rls_failed:
        rls_receipt_verdict = "COUNTEREXAMPLE" if rls_verdict_value == "LEAK" else "UNVERIFIED"
        return discharged, "RLS_CATALOG_EQUIVALENCE", rls_receipt_verdict
    return discharged, None, "PROVEN"


def _resolve_eval_dag(
    full_dag: LemmaDAG, lemma_ids: list[str] | None
) -> tuple[LemmaDAG, set[str] | None]:
    """Validate optional lemma_ids subset and construct its dependency-closed LemmaDAG."""
    if lemma_ids is None:
        return full_dag, None
    known_ids = {s.lemma_id for s in full_dag.topological_specs()}
    if any(lid not in known_ids for lid in lemma_ids):
        raise ProblemException(
            code="UNKNOWN_SECURITY_LEMMA",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Unknown Security Lemma",
            detail=("Requested lemma_id is not registered in the active security lemma catalog."),
        )
    if not lemma_ids:
        return full_dag, None
    closure = _dependency_closure(full_dag, lemma_ids)
    return LemmaDAG([full_dag.get(lid) for lid in closure]), set(lemma_ids)


@router.post(
    "/verify",
    response_model=LemmaReportOut,
    summary="Run live security lemma verification and record hash-chained proof receipt",
)
async def post_verify_admin_security_lemmas(
    body: LemmaVerifyRequest,
    caller: ServerAdmin,
    session: Session,
    request: Request,
    response: Response,
) -> LemmaReportOut:
    """Execute live LemmaDAG proof, DRT, and catalog-only RLS audit (SERVER_ADMIN + AAL2)."""
    response.headers["Cache-Control"] = "no-store"
    sem = _get_verify_semaphore(request.app.state)
    try:
        await asyncio.wait_for(sem.acquire(), timeout=_VERIFY_ACQUIRE_TIMEOUT_S)
    except TimeoutError as exc:
        raise ProblemException(
            code="PROBE_CONCURRENCY_LIMIT",
            status=status.HTTP_429_TOO_MANY_REQUESTS,
            title="Too Many Concurrent Verifications",
            detail="Formal lemma verification concurrency limit exceeded; retry shortly.",
        ) from exc

    try:
        async with timing_floor(floor_ms=25.0):
            ws_id = ensure_verified_workspace_id(caller, session)
            full_dag = build_canonical_lemma_dag()
            eval_dag, filter_ids = _resolve_eval_dag(full_dag, body.lemma_ids)

            prover = FiniteDomainProver(permutations=body.complexity_permutations)
            proof_report = await asyncio.to_thread(
                eval_dag.prove_all,
                prover=prover,
                verify_canaries=True,
            )
            drt_report = await asyncio.to_thread(
                run_drt_suite,
                eval_dag,
                seed=DEFAULT_DRT_SEED,
                samples_per_lemma=body.drt_samples_per_lemma,
            )
            verified_at = datetime.now(UTC)

            rls_report: RlsEquivalenceReport | None = None
            if body.include_rls:
                rls_report = await verify_rls_catalog_equivalence(
                    session, run_equivalence_probes=False
                )

            smt2_bundle: dict[str, str] | None = None
            if body.include_smt2:
                if filter_ids is None:
                    smt2_bundle = await asyncio.to_thread(export_catalog_smt2, eval_dag)
                else:
                    smt2_bundle = await asyncio.to_thread(
                        lambda: {
                            lid: export_lemma_smt2(eval_dag.get(lid)) for lid in sorted(filter_ids)
                        }
                    )

            discharged, failed, receipt_verdict = _summarize_closure_verdict(
                eval_dag,
                proof_report,
                drt_report,
                rls_failed=rls_report is not None and not rls_report.all_proven,
                rls_verdict_value=(
                    str(rls_report.overall_verdict.value) if rls_report is not None else None
                ),
                filter_ids=filter_ids,
            )

            master_kek, master_kek_kid = _extract_app_key_material(request)
            req_id = getattr(request.state, "request_id", None)
            receipt = build_lemma_proof_receipt(
                theorem_id="ADMIN_SECURITY_LEMMA_SUITE",
                discharged_lemmas=discharged,
                failed_lemma=failed,
                spec_tree_sha256=proof_report.catalog_merkle_root,
                verdict=receipt_verdict,
                request_id=str(req_id) if req_id is not None else None,
                principal_id=caller.principal_id,
                agent_principal_id=caller.agent_principal_id,
                workspace_id=ws_id,
                object_id=None,
                capability_mask=0,
                capabilities=(),
                delegation_depth=1 if caller.agent_principal_id is not None else 0,
                duration_us=round(
                    (proof_report.total_duration_ms + drt_report.duration_ms) * 1000.0
                ),
                master_kek=master_kek,
                master_kek_kid=master_kek_kid,
            )
            await record_lemma_receipt(
                session,
                receipt=receipt,
                event_type=ActivityEventType.LEMMA_VERIFICATION_EXECUTED,
                workspace_id=ws_id,
                object_id=None,
                actor_principal_id=caller.principal_id,
                master_kek=master_kek,
            )

            receipt_out = LemmaProofReceiptOut.from_receipt(receipt)
            return _serialize_report(
                dag=eval_dag,
                proof_report=proof_report,
                drt_report=drt_report,
                rls_report=rls_report,
                verified_at=verified_at,
                verification_mode="live",
                is_server_admin=True,
                filter_ids=filter_ids,
                receipt=receipt_out,
                smt2_bundle=smt2_bundle,
            )
    finally:
        sem.release()


@router.get(
    "/receipts",
    response_model=LemmaReceiptsResponseOut,
    summary="List recent workspace-visible hash-chained lemma proof receipts",
)
async def get_admin_security_lemma_receipts(  # noqa: PLR0913, PLR0917
    caller: WsOrServerAdmin,
    session: Session,
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    verdict: Annotated[str | None, Query(max_length=40)] = None,
    object_id: Annotated[uuid.UUID | None, Query()] = None,
) -> LemmaReceiptsResponseOut:
    """List workspace-visible LemmaProofReceipt rows under FORCE RLS with integrity check."""
    response.headers["Cache-Control"] = "no-store"
    async with timing_floor(floor_ms=25.0):
        if verdict is not None and verdict not in (*_VALID_VERDICTS, "UNVERIFIED"):
            raise ProblemException(
                code="INVALID_PROOF_RECEIPT",
                status=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Invalid Proof Receipt",
                detail="Requested verdict filter is not a valid kb-lemma-receipt/v1 verdict.",
            )
        ws_id = ensure_verified_workspace_id(caller, session)
        is_sa = await _is_server_admin(session, request=request, caller=caller)
        master_kek, _ = _extract_app_key_material(request)
        session_factory = getattr(request.app.state, "session_factory", None)
        read_ctx = (
            build_read_only_admin_rls_context(request, caller, target_workspace_id=ws_id)
            if (
                session_factory is not None
                and "admin:read" in caller.token_scopes
                and "admin:write" not in caller.token_scopes
            )
            else None
        )
        if read_ctx is not None and session_factory is not None:
            # p6_71 keeps activity_records_select_rls fail-closed for admin:read;
            # run only this read-only SELECT in an isolated session after WsOrServerAdmin gate.
            async with session_factory.session(read_ctx) as read_session:
                rows = await list_workspace_lemma_receipts(
                    read_session,
                    workspace_id=ws_id,
                    limit=limit,
                    verdict=verdict,
                    object_id=object_id,
                    is_server_admin=is_sa,
                    master_kek=master_kek,
                )
        else:
            rows = await list_workspace_lemma_receipts(
                session,
                workspace_id=ws_id,
                limit=limit,
                verdict=verdict,
                object_id=object_id,
                is_server_admin=is_sa,
                master_kek=master_kek,
            )
        items = [
            LemmaReceiptItemOut(
                activity_id=row.activity_id,
                created_at=row.created_at,
                event_type=row.event_type,
                workspace_id=row.workspace_id,
                object_id=row.object_id,
                object_type=row.object_type,
                canonical_key=row.canonical_key,
                actor_principal_id=row.actor_principal_id,
                actor_display_name=row.actor_display_name,
                integrity_verified=row.integrity_verified,
                receipt=row.receipt,
            )
            for row in rows
        ]
        return LemmaReceiptsResponseOut(count=len(items), items=items)
