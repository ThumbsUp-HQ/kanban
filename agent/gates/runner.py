# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Background runner executing GateWorker against asynchronous transition gates (S14.3, KAN-45)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import or_, select, text

from agent.gates.worker import GateWorker, HarnessRegistry
from agent.harnesses.in_app_sdk import REALITY_CHECKER_SLUGS
from database.models.activity import ActivityRecord
from database.models.agent_definition import AgentDefinition
from database.models.ai import AIProviderConfig
from database.models.issues import Issue, IssueComment
from database.models.principals import Principal
from database.models.projects import Project, WorkflowState
from database.models.repo_binding import ProjectRepoBinding
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.session import RLSContext, RLSSessionFactory
from kanban.security.ephemeral_mcp_tokens import (
    ALLOWED_EPHEMERAL_TOOLS as _EPH_ALLOWED_TOOLS,
)
from kanban.security.ephemeral_mcp_tokens import (
    MAX_ALLOWED_EPHEMERAL_TOOLS,
    MAX_EPHEMERAL_TTL_SECONDS,
    mint_ephemeral_token,
    renew_ephemeral_token,
    revoke_ephemeral_tokens_by_execution,
)
from kanban.security.lemmas.attenuation import (
    ALLOWED_EPHEMERAL_TOOLS,
    MAX_DELEGATION_DEPTH,
    MAX_EPHEMERAL_CALLS,
    MAX_EPHEMERAL_TTL_NS,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import Capability, capabilities_to_names
from kanban.security.lemmas.receipts import (
    FINGERPRINT_12_RE,
    LemmaProofReceipt,
    build_lemma_proof_receipt,
    get_cached_catalog_digest_meta,
)
from kanban.security.lemmas.witness import (
    AttenuatedDelegationProven,
    LemmaWitness,
    WitnessBindingError,
    WitnessForgeryError,
)
from kanban.security.scrubber import scrub_text
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import resolve_effective_gate_timeout_ms

if TYPE_CHECKING:
    from agent.context.transition_context import RenderedContext, RepoContext

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_GATE_EPHEMERAL_TOOLS",
    "GATE_CONFINEMENT_DISCHARGED_LEMMAS",
    "GATE_CONFINEMENT_THEOREM_ID",
    "GateAttenuationResult",
    "GateAttenuationViolationError",
    "GateRunner",
    "GateWorkerRunner",
    "attest_gate_dispatch_attenuation",
    "resolve_ephemeral_gate_ttl_seconds",
    "start_gate_worker",
]

GATE_CONFINEMENT_THEOREM_ID: Final[str] = "THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION"
GATE_CONFINEMENT_DISCHARGED_LEMMAS: Final[tuple[str, ...]] = (
    "SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN",
    "SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",
    "SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN",
    "LEM_MCP_CONNECTION_SCOPE_NARROWING",
    "LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT",
    "LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT",
    "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
    "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
    "THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
)
DEFAULT_GATE_EPHEMERAL_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_tickets", "read_ticket", "search_knowledge", "read_doc"}
)
MAX_TRANSITION_HOP_DEPTH: Final[int] = 3
_ACTIVE_EXECUTION_STATES: Final[frozenset[str]] = frozenset({"running_sync", "pending_async"})
_MAX_CAP_MASK: Final[int] = 0xFF


@dataclass(frozen=True, slots=True)
class GateAttenuationResult:
    """Verified AMEP I1..I6 gate delegation witness and scrubbed proof receipt."""

    witness: LemmaWitness[AttenuatedDelegationProven]
    receipt: LemmaProofReceipt


class GateAttenuationViolationError(RuntimeError):
    """Fail-closed pre-launch abort when gate delegation claims violate AMEP I1..I6."""

    def __init__(
        self,
        *,
        code: str,
        invariant_id: str,
        failed_lemma: str,
        detail: str,
        receipt: LemmaProofReceipt,
    ) -> None:
        """Initialize pre-launch attenuation failure with attached COUNTEREXAMPLE receipt."""
        super().__init__(f"{code} ({invariant_id}): {detail}")
        self.code = code
        self.invariant_id = invariant_id
        self.failed_lemma = failed_lemma
        self.detail = detail
        self.receipt = receipt


def resolve_ephemeral_gate_ttl_seconds(timeout_ms: float | None) -> int:
    """Compute ephemeral gate token TTL in seconds aligned with timeout_ms up to 3600s."""
    if timeout_ms is None or isinstance(timeout_ms, bool):
        return MAX_EPHEMERAL_TTL_SECONDS
    try:
        numeric_ms = float(timeout_ms)
    except (TypeError, ValueError):
        return MAX_EPHEMERAL_TTL_SECONDS
    if not math.isfinite(numeric_ms) or numeric_ms <= 0:
        return 1
    return min(MAX_EPHEMERAL_TTL_SECONDS, max(1, math.ceil(numeric_ms / 1000.0)))


def _extract_attr_or_key(source: object, key: str) -> object:
    """Read key from dict or attribute from non-dict object, ignoring MagicMock auto-attrs."""
    if isinstance(source, dict):
        return source.get(key)
    val = getattr(source, key, None)
    if type(val).__module__.startswith("unittest.mock"):
        return None
    return val


def _resolve_entity_uuid(raw: object, *, kind: str, fallback_seed: str) -> uuid.UUID:
    """Resolve a UUID from an explicit UUID/string or deterministic UUIDv5 fallback."""
    if isinstance(raw, uuid.UUID):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned:
            with contextlib.suppress(ValueError):
                return uuid.UUID(cleaned)
            return uuid.uuid5(uuid.NAMESPACE_OID, f"kb-gate:{kind}:{cleaned}")
    return uuid.uuid5(uuid.NAMESPACE_OID, f"kb-gate:{kind}:{fallback_seed}")


def _resolve_uuid_allowlist(
    raw: object,
    *,
    kind: str,
    default_uuid: uuid.UUID,
) -> frozenset[uuid.UUID] | None:
    """Coerce an optional sequence/set/single UUID allowlist into frozenset[uuid.UUID]."""
    if raw is None:
        return frozenset({default_uuid})
    if isinstance(raw, str) and raw.strip() == "*":
        return None
    if isinstance(raw, (uuid.UUID, str)):
        return frozenset({_resolve_entity_uuid(raw, kind=kind, fallback_seed="single")})
    if isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset(
            _resolve_entity_uuid(item, kind=kind, fallback_seed=f"idx-{idx}")
            for idx, item in enumerate(raw)
        )
    return frozenset({default_uuid})


def _resolve_ephemeral_tools(
    ephemeral_claims: dict[str, Any],
    agent_def: object,
) -> frozenset[str] | None:
    """Resolve Step 2 ephemeral allowed_tools preserving explicit negative overrides."""
    if "allowed_tools" in ephemeral_claims:
        raw_tools = ephemeral_claims["allowed_tools"]
        if raw_tools is None:
            return None
        if isinstance(raw_tools, (list, tuple, set, frozenset)):
            return frozenset(str(t) for t in raw_tools)
        return frozenset()
    agent_tools = _extract_attr_or_key(agent_def, "mcp_allowed_tools")
    if isinstance(agent_tools, (list, tuple, set, frozenset)) and len(agent_tools) > 0:
        return frozenset(str(t) for t in agent_tools)
    return DEFAULT_GATE_EPHEMERAL_TOOLS


def _assert_valid_transition_hop_depth(execution: object) -> None:
    """Validate cascaded workflow transition hop_depth in 0..MAX_TRANSITION_HOP_DEPTH."""
    raw_hop_depth = _extract_attr_or_key(execution, "hop_depth")
    if raw_hop_depth is None:
        return
    if (
        isinstance(raw_hop_depth, int)
        and not isinstance(raw_hop_depth, bool)
        and 0 <= int(raw_hop_depth) <= MAX_TRANSITION_HOP_DEPTH
    ):
        return
    inv_id = "AMEP_I1"
    detail = (
        f"Workflow transition hop_depth {raw_hop_depth!r} violates "
        f"0 <= hop_depth <= {MAX_TRANSITION_HOP_DEPTH}."
    )
    raise DelegationAttenuationError(inv_id, detail, step_index=0)


def attest_gate_dispatch_attenuation(  # noqa: PLR0913, PLR0915
    *,
    ctx: RenderedContext,
    execution: object,
    issue: object,
    agent_def: object,
    payload: dict[str, Any] | None = None,
    execution_id: str = "",
    hook_id: str = "",
    timeout_ms: int = 60_000,
) -> GateAttenuationResult:
    """Verify AMEP I1..I6 3-hop gate confinement before harness launch and attach proof_receipt."""
    t0_ns = time.perf_counter_ns()
    payload_dict = payload if isinstance(payload, dict) else {}
    raw_claims = (
        payload_dict.get("ephemeral_claims")
        or _extract_attr_or_key(execution, "ephemeral_claims")
        or _extract_attr_or_key(agent_def, "ephemeral_claims")
    )
    ephemeral_claims: dict[str, Any] = dict(raw_claims) if isinstance(raw_claims, dict) else {}

    now_ns = (
        int(ephemeral_claims["now_mono_ns"])
        if isinstance(ephemeral_claims.get("now_mono_ns"), int)
        and not isinstance(ephemeral_claims.get("now_mono_ns"), bool)
        else time.monotonic_ns()
    )

    eff_exec_seed = (
        execution_id
        or str(_extract_attr_or_key(execution, "id") or "")
        or (ctx.execution_id or "default-exec")
    )
    exec_uuid = _resolve_entity_uuid(eff_exec_seed, kind="execution", fallback_seed="exec")
    hook_uuid = _resolve_entity_uuid(
        hook_id or _extract_attr_or_key(execution, "hook_id"),
        kind="hook",
        fallback_seed=f"hook:{eff_exec_seed}",
    )
    ws_uuid = _resolve_entity_uuid(
        _extract_attr_or_key(execution, "workspace_id") or payload_dict.get("workspace_id"),
        kind="workspace",
        fallback_seed="default-ws",
    )
    proj_uuid = _resolve_entity_uuid(
        _extract_attr_or_key(execution, "project_id")
        or _extract_attr_or_key(execution, "project_key")
        or payload_dict.get("project_id"),
        kind="project",
        fallback_seed="default-proj",
    )
    issue_uuid = _resolve_entity_uuid(
        _extract_attr_or_key(execution, "issue_id")
        or _extract_attr_or_key(issue, "id")
        or _extract_attr_or_key(issue, "key"),
        kind="issue",
        fallback_seed=f"issue:{eff_exec_seed}",
    )
    invoking_pid = _resolve_entity_uuid(
        _extract_attr_or_key(execution, "invoking_principal_id")
        or _extract_attr_or_key(execution, "actor")
        or payload_dict.get("admin_principal_id"),
        kind="principal",
        fallback_seed="invoking-principal",
    )
    agent_pid = _resolve_entity_uuid(
        _extract_attr_or_key(agent_def, "agent_principal_id")
        or _extract_attr_or_key(agent_def, "principal_id")
        or payload_dict.get("agent_principal_id")
        or _extract_attr_or_key(agent_def, "slug"),
        kind="agent",
        fallback_seed="gate-agent",
    )

    raw_exec_status = _extract_attr_or_key(execution, "execution_status")
    exec_status_ok = (
        raw_exec_status in _ACTIVE_EXECUTION_STATES if isinstance(raw_exec_status, str) else True
    )
    raw_inv_active = _extract_attr_or_key(execution, "invoking_principal_active")
    invoking_active = bool(raw_inv_active) if isinstance(raw_inv_active, bool) else True
    root_active = bool(ephemeral_claims.get("root_active", invoking_active and exec_status_ok))

    agent_ws_uuid = _resolve_entity_uuid(
        _extract_attr_or_key(agent_def, "agent_workspace_id") or ws_uuid,
        kind="workspace",
        fallback_seed="default-ws",
    )
    scope_proj_uuid = _resolve_entity_uuid(
        _extract_attr_or_key(agent_def, "agent_project_id")
        or _extract_attr_or_key(execution, "hook_project_id")
        or proj_uuid,
        kind="project",
        fallback_seed="default-proj",
    )
    raw_agent_active = _extract_attr_or_key(agent_def, "agent_principal_active")
    agent_active = bool(raw_agent_active) if isinstance(raw_agent_active, bool) else True
    raw_hook_enabled = _extract_attr_or_key(execution, "hook_enabled")
    hook_enabled = bool(raw_hook_enabled) if isinstance(raw_hook_enabled, bool) else True
    scope_active = bool(ephemeral_claims.get("scope_active", agent_active and hook_enabled))

    raw_eph = getattr(ctx, "ephemeral_token", None)
    eph_bytes = bytes(raw_eph) if raw_eph is not None else b""
    verdict_nonce = getattr(ctx, "verdict_nonce", None)
    collector = getattr(ctx, "transcript_collector", None)
    eph_str = eph_bytes.decode("utf-8", errors="ignore")
    fp12 = str(ephemeral_claims.get("token_fingerprint_12") or fingerprint_token_12(eph_bytes))
    request_id = f"gate-exec:{eff_exec_seed}:{hook_id or 'default'}"
    spec_tree_sha256 = get_cached_catalog_digest_meta()[0]

    bounded_timeout_ns = min(MAX_EPHEMERAL_TTL_NS, max(1, int(timeout_ms)) * 1_000_000)
    leaf_principal_uuid = _resolve_entity_uuid(
        ephemeral_claims.get("principal_id", invoking_pid),
        kind="principal",
        fallback_seed="invoking-principal",
    )
    leaf_agent_uuid = _resolve_entity_uuid(
        ephemeral_claims.get("agent_principal_id", agent_pid),
        kind="agent",
        fallback_seed="gate-agent",
    )
    leaf_ws_allowlist = _resolve_uuid_allowlist(
        ephemeral_claims.get("workspace_allowlist", ephemeral_claims.get("workspace_id")),
        kind="workspace",
        default_uuid=ws_uuid,
    )
    leaf_proj_allowlist = _resolve_uuid_allowlist(
        ephemeral_claims.get("project_allowlist", ephemeral_claims.get("project_id")),
        kind="project",
        default_uuid=proj_uuid,
    )
    leaf_cap_mask = (
        int(ephemeral_claims["capability_mask"])
        if "capability_mask" in ephemeral_claims
        and isinstance(ephemeral_claims["capability_mask"], int)
        and not isinstance(ephemeral_claims["capability_mask"], bool)
        else int(Capability.VIEW)
    )
    leaf_tools = _resolve_ephemeral_tools(ephemeral_claims, agent_def)
    leaf_calls = ephemeral_claims.get("remaining_calls", MAX_EPHEMERAL_CALLS)
    leaf_issued_ns = int(ephemeral_claims.get("issued_at_mono_ns", now_ns))
    if "ttl_ns" in ephemeral_claims and isinstance(ephemeral_claims["ttl_ns"], int):
        leaf_expires_ns: int | None = leaf_issued_ns + int(ephemeral_claims["ttl_ns"])
    elif "expires_at_mono_ns" in ephemeral_claims:
        raw_exp = ephemeral_claims["expires_at_mono_ns"]
        leaf_expires_ns = int(raw_exp) if raw_exp is not None else None
    else:
        leaf_expires_ns = now_ns + bounded_timeout_ns
    leaf_depth = int(ephemeral_claims.get("depth", 2))
    leaf_max_depth = int(ephemeral_claims.get("max_depth", MAX_DELEGATION_DEPTH))
    leaf_active = bool(ephemeral_claims.get("active", True))

    try:
        _assert_valid_transition_hop_depth(execution)
        step0 = DelegationStep(
            step_kind="workflow_execution",
            credential_id=exec_uuid,
            token_fingerprint_12=None,
            principal_id=invoking_pid,
            agent_principal_id=agent_pid,
            workspace_allowlist=frozenset({ws_uuid}),
            project_allowlist=frozenset({proj_uuid}),
            capability_mask=int(Capability.VIEW),
            allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
            remaining_calls=MAX_EPHEMERAL_CALLS,
            issued_at_mono_ns=now_ns,
            expires_at_mono_ns=now_ns + MAX_EPHEMERAL_TTL_NS,
            depth=0,
            max_depth=MAX_DELEGATION_DEPTH,
            active=root_active,
        )
        step1 = DelegationStep(
            step_kind="connection_scope",
            credential_id=hook_uuid,
            token_fingerprint_12=None,
            principal_id=invoking_pid,
            agent_principal_id=agent_pid,
            workspace_allowlist=frozenset({agent_ws_uuid}),
            project_allowlist=frozenset({scope_proj_uuid}),
            capability_mask=int(Capability.VIEW),
            allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
            remaining_calls=MAX_EPHEMERAL_CALLS,
            issued_at_mono_ns=now_ns,
            expires_at_mono_ns=now_ns + bounded_timeout_ns,
            depth=1,
            max_depth=MAX_DELEGATION_DEPTH,
            active=scope_active,
        )
        step2 = DelegationStep(
            step_kind="ephemeral_token",
            credential_id=exec_uuid,
            token_fingerprint_12=fp12,
            principal_id=leaf_principal_uuid,
            agent_principal_id=leaf_agent_uuid,
            workspace_allowlist=leaf_ws_allowlist,
            project_allowlist=leaf_proj_allowlist,
            capability_mask=leaf_cap_mask,
            allowed_tools=leaf_tools,
            remaining_calls=leaf_calls,
            issued_at_mono_ns=leaf_issued_ns,
            expires_at_mono_ns=leaf_expires_ns,
            depth=leaf_depth,
            max_depth=leaf_max_depth,
            active=leaf_active,
        )
        witness = verify_attenuation_chain(
            (step0, step1, step2),
            now_mono_ns=now_ns,
            workspace_id=ws_uuid,
            request_id=request_id,
        )
        witness.assert_bound(
            principal_id=invoking_pid,
            agent_principal_id=agent_pid,
            require_agent_match=True,
            workspace_id=ws_uuid,
            required_mask=int(Capability.VIEW),
            request_id=request_id,
            now_mono_ns=now_ns,
        )
    except (
        DelegationRevokedError,
        DelegationAttenuationError,
        WitnessBindingError,
        WitnessForgeryError,
        TypeError,
        ValueError,
    ) as exc:
        if isinstance(exc, DelegationRevokedError):
            err_code = "DELEGATION_CHAIN_REVOKED"
            invariant_id = "AMEP_I6"
            failed_lemma = "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS"
            detail = exc.detail
        elif isinstance(exc, DelegationAttenuationError):
            err_code = "DELEGATION_ATTENUATION_VIOLATION"
            invariant_id = exc.invariant_id
            failed_lemma = "INV_AMEP_DELEGATION_ATTENUATION_CHAIN"
            detail = exc.detail
        else:
            err_code = "DELEGATION_ATTENUATION_VIOLATION"
            invariant_id = "AMEP_STEP_INVALID"
            failed_lemma = "INV_AMEP_DELEGATION_ATTENUATION_CHAIN"
            detail = "Invalid ephemeral delegation step or witness binding."

        safe_fp12 = fp12 if FINGERPRINT_12_RE.fullmatch(fp12) is not None else None
        safe_mask = leaf_cap_mask if 0 <= leaf_cap_mask <= _MAX_CAP_MASK else 0
        elapsed_us = max(0, (time.perf_counter_ns() - t0_ns) // 1000)
        fail_receipt = build_lemma_proof_receipt(
            theorem_id=GATE_CONFINEMENT_THEOREM_ID,
            discharged_lemmas=(),
            failed_lemma=failed_lemma,
            spec_tree_sha256=spec_tree_sha256,
            verdict="COUNTEREXAMPLE",
            request_id=request_id,
            principal_id=invoking_pid,
            agent_principal_id=agent_pid,
            workspace_id=ws_uuid,
            object_id=issue_uuid,
            capability_mask=safe_mask,
            capabilities=capabilities_to_names(Capability(safe_mask)),
            delegation_depth=max(0, leaf_depth),
            credential_fingerprint_12=safe_fp12,
            duration_us=elapsed_us,
            verdict_nonce=verdict_nonce,
            extra_secrets=(eph_str,) if eph_str else (),
        )
        if collector is not None:
            collector.harness_metadata["proof_receipt"] = fail_receipt.to_dict()
        raise GateAttenuationViolationError(
            code=err_code,
            invariant_id=invariant_id,
            failed_lemma=failed_lemma,
            detail=detail,
            receipt=fail_receipt,
        ) from exc

    elapsed_us = max(0, (time.perf_counter_ns() - t0_ns) // 1000)
    proven_receipt = build_lemma_proof_receipt(
        theorem_id=GATE_CONFINEMENT_THEOREM_ID,
        discharged_lemmas=GATE_CONFINEMENT_DISCHARGED_LEMMAS,
        failed_lemma=None,
        spec_tree_sha256=spec_tree_sha256,
        verdict="PROVEN",
        request_id=request_id,
        principal_id=invoking_pid,
        agent_principal_id=agent_pid,
        workspace_id=ws_uuid,
        object_id=issue_uuid,
        capability_mask=int(Capability.VIEW),
        capabilities=capabilities_to_names(Capability.VIEW),
        delegation_depth=leaf_depth,
        credential_fingerprint_12=fp12,
        duration_us=elapsed_us,
        verdict_nonce=verdict_nonce,
        extra_secrets=(eph_str,) if eph_str else (),
    )
    if collector is not None:
        collector.harness_metadata["proof_receipt"] = proven_receipt.to_dict()
    return GateAttenuationResult(witness=witness, receipt=proven_receipt)


MAX_GATE_COMMENTS = 200
_MIN_OLLAMA_NUM_CTX = 2048
_MAX_CONTEXT_TOKENS = 2_097_152


def _extract_valid_ctx_int(raw_val: object) -> int | None:
    if (
        raw_val is not None
        and not isinstance(raw_val, bool)
        and isinstance(raw_val, int)
        and _MIN_OLLAMA_NUM_CTX <= raw_val <= _MAX_CONTEXT_TOKENS
    ):
        return int(raw_val)
    return None


async def _load_issue_comments(session: Any, issue_id: uuid.UUID) -> list[dict[str, Any]]:  # noqa: ANN401
    """Load all non-deleted ticket comments (oldest first, bounded) as plain dicts."""
    rows = (
        (
            await session.execute(
                select(IssueComment)
                .where(
                    IssueComment.issue_id == issue_id,
                    IssueComment.deleted_at.is_(None),
                    IssueComment.author_id.not_in(
                        select(AgentDefinition.principal_id).where(
                            AgentDefinition.workspace_id == IssueComment.workspace_id,
                            AgentDefinition.principal_id.is_not(None),
                        )
                    ),
                    IssueComment.author_id.not_in(
                        select(Principal.id).where(
                            Principal.workspace_id == IssueComment.workspace_id,
                            Principal.principal_type.in_(("AGENT", "SERVICE_PRINCIPAL")),
                        )
                    ),
                )
                .order_by(IssueComment.created_at.asc())
                .limit(MAX_GATE_COMMENTS)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "body": c.body_markdown,
            "author": str(c.author_id),
            "provenance_tier": c.provenance_tier,
        }
        for c in rows
    ]


async def _load_repo_context(session: Any, project_id: uuid.UUID) -> RepoContext | None:  # noqa: ANN401
    """Resolve a read-only RepoContext from the project's repo binding, or None."""
    binding = (
        await session.execute(
            select(ProjectRepoBinding)
            .where(ProjectRepoBinding.project_id == project_id)
            .order_by(ProjectRepoBinding.slug.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if binding is None:
        return None
    from agent.context.repo_context import resolve_repo_context  # noqa: PLC0415
    from agent.context.transition_context import RepoContext as _RepoContext  # noqa: PLC0415
    from database.models.workspace_settings import WorkspaceSettings  # noqa: PLC0415
    from kanban.repos.mirror import MirrorManager, MirrorPolicy  # noqa: PLC0415

    settings = (
        await session.execute(
            select(WorkspaceSettings).where(WorkspaceSettings.workspace_id == binding.workspace_id)
        )
    ).scalar_one_or_none()
    air_gap = bool(getattr(settings, "air_gap_mode", False))
    allow_file = os.environ.get("KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS") == "1"
    mgr = MirrorManager(policy=MirrorPolicy(allow_file_protocol=allow_file))
    try:
        resolved = await resolve_repo_context(
            binding,
            sync=True,
            mirror_manager=mgr,
            policy=MirrorPolicy(allow_file_protocol=allow_file),
            air_gap_mode=air_gap,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Repo context unavailable for project %s: %s", project_id, scrub_text(str(exc))
        )
        with contextlib.suppress(Exception):
            await session.flush()
        return None
    with contextlib.suppress(Exception):
        await session.flush()
    return _RepoContext(head_commit=resolved.head_commit, mirror_path=resolved.mirror_path)


def _coerce_uuid(val: object) -> uuid.UUID | None:
    """Convert a UUID or non-empty UUID string to uuid.UUID, else None."""
    if val is None:
        return None
    if isinstance(val, uuid.UUID):
        return val
    text_val = str(val).strip()
    if not text_val:
        return None
    return uuid.UUID(text_val)


async def _load_latest_verification_proof(
    session: Any,  # noqa: ANN401
    issue_id: uuid.UUID,
) -> dict[str, Any] | None:
    """Load the pending or latest WORK_COMPLETED verification_proof payload for an issue."""
    act_proof: dict[str, Any] | None = None
    try:
        res = await session.execute(
            select(ActivityRecord)
            .where(
                ActivityRecord.object_id == issue_id,
                ActivityRecord.event_type == "WORK_COMPLETED",
            )
            .order_by(ActivityRecord.recorded_at.desc(), ActivityRecord.chain_seq.desc())
            .limit(1)
        )
        row = res.scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not load WORK_COMPLETED proof for issue %s: %s", issue_id, exc)
        row = None

    if row is not None and (
        isinstance(row, ActivityRecord) or getattr(row, "event_type", None) == "WORK_COMPLETED"
    ):
        payload: object
        if getattr(row, "encryption_ver", 0) == 1:
            try:
                from database.models.activity_key import ActivityRecordKey  # noqa: PLC0415
                from kanban.services.crypto_shred import unwrap_activity_payload  # noqa: PLC0415

                key_row = (
                    await session.execute(
                        select(ActivityRecordKey).where(ActivityRecordKey.activity_id == row.id)
                    )
                ).scalar_one_or_none()
                payload = unwrap_activity_payload(row, key_row)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not unwrap encrypted WORK_COMPLETED payload: %s", exc)
                payload = None
        else:
            payload = getattr(row, "payload", None)

        if isinstance(payload, dict) and any(
            k in payload for k in ("artifacts", "reality_checker", "qa_dir")
        ):
            act_proof = dict(payload)

    try:
        exec_res = await session.execute(
            select(WorkflowTransitionExecution)
            .where(
                WorkflowTransitionExecution.issue_id == issue_id,
                WorkflowTransitionExecution.status == "pending_async",
            )
            .order_by(WorkflowTransitionExecution.created_at.desc())
            .limit(1)
        )
        pending_exec = exec_res.scalar_one_or_none()
        if pending_exec is not None and (
            isinstance(pending_exec, WorkflowTransitionExecution)
            or hasattr(pending_exec, "verdict_json")
        ):
            verdict = getattr(pending_exec, "verdict_json", None)
            if isinstance(verdict, dict) and verdict.get("pending_complete_work"):
                vp = verdict.get("verification_proof")
                if isinstance(vp, dict) and any(
                    k in vp for k in ("artifacts", "reality_checker", "qa_dir")
                ):
                    return dict(vp)
                return None
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not check pending_complete_work proof for issue %s: %s", issue_id, exc)

    return act_proof


class GateWorkerRunner:
    """Consumes pending transition gate invocations and coordinates asynchronous decisions."""

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        session_factory: RLSSessionFactory | None = None,
        harness_registry: HarnessRegistry | None = None,
        poll_interval_s: float = 1.0,
        workspace_id: uuid.UUID | None = None,
        admin_principal_id: uuid.UUID | None = None,
        worker_id: str | None = None,
        heartbeat_interval_s: float = 20.0,
        lease_ttl_s: float = 60.0,
        secret_session_factory: RLSSessionFactory | None = None,
    ) -> None:
        """Initialize runner with session factory, harness registry, and poll interval."""
        self.session_factory = session_factory
        self.secret_session_factory = secret_session_factory
        self.registry = harness_registry or HarnessRegistry()
        self.poll_interval_s = poll_interval_s
        self.workspace_id = workspace_id
        self.admin_principal_id = admin_principal_id
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.heartbeat_interval_s = heartbeat_interval_s
        self.lease_ttl_s = lease_ttl_s
        self.worker = GateWorker(
            registry=self.registry,
            coordinator=self,
            entity_loader=self._load_entities,
        )
        self._active_invocations: set[uuid.UUID] = set()
        self._execution_contexts: dict[uuid.UUID, dict[str, Any]] = {}
        self._active_ephemeral_tokens: dict[uuid.UUID, str] = {}

    @property
    def active_invocations(self) -> frozenset[uuid.UUID]:
        """Active leased invocation IDs currently being processed."""
        return frozenset(self._active_invocations)

    async def _resolve_workspace_and_admin(
        self,
    ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
        """Resolve target workspace and administrative/agent principal."""
        ws_id = self.workspace_id
        admin_pid = self.admin_principal_id

        if ws_id is not None and admin_pid is not None:
            return ws_id, admin_pid

        if self.session_factory is None:
            return ws_id, admin_pid

        engine = getattr(self.session_factory, "engine", None) or getattr(
            self.session_factory, "_engine", None
        )
        if engine is not None:
            try:
                async with engine.connect() as conn:
                    if ws_id is None:
                        res = await conn.execute(text("SELECT get_default_workspace_id()"))
                        ws_id = res.scalar()
                    if admin_pid is None:
                        res = await conn.execute(
                            text("SELECT principal_id FROM kb_auth.local_get_credential('admin')")
                        )
                        row = res.first()
                        if row is not None:
                            admin_pid = row[0]
                    if admin_pid is None and ws_id is not None:
                        res = await conn.execute(
                            text("SELECT kb_auth.resolve_gate_worker_principal(:ws_id)"),
                            {"ws_id": ws_id},
                        )
                        resolved_pid = res.scalar_one_or_none()
                        if isinstance(resolved_pid, uuid.UUID):
                            admin_pid = resolved_pid
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not resolve workspace/admin from DB: %s", exc)

        return ws_id, admin_pid

    def _build_admin_ctx(self, execution_id: object) -> RLSContext:
        """Build an AAL2 admin RLSContext bound to the execution workspace and principal."""
        exec_uuid = _coerce_uuid(execution_id)
        ctx_info = self._execution_contexts.get(exec_uuid, {}) if exec_uuid else {}
        ws_id = ctx_info.get("workspace_id") or self.workspace_id or uuid.UUID(int=0)
        p_id = (
            ctx_info.get("admin_principal_id")
            or self.admin_principal_id
            or ctx_info.get("agent_principal_id")
            or uuid.UUID(int=0)
        )
        return RLSContext(
            principal_id=p_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
        )

    async def _mint_execution_ephemeral_token(self, item: dict[str, Any]) -> str | None:
        """Mint an execution-bound ephemeral MCP token aligned to timeout_ms up to 3600s."""
        if self.session_factory is None:
            return None
        ws_id = item.get("workspace_id")
        exec_id = item.get("execution_id")
        inv_pid = item.get("invoking_principal_id")
        agent_pid = item.get("agent_principal_id")
        proj_id = item.get("project_id")
        if not (
            isinstance(ws_id, uuid.UUID)
            and isinstance(exec_id, uuid.UUID)
            and isinstance(inv_pid, uuid.UUID)
            and isinstance(agent_pid, uuid.UUID)
            and isinstance(proj_id, uuid.UUID)
        ):
            return None

        ttl_seconds = resolve_ephemeral_gate_ttl_seconds(item.get("timeout_ms"))
        raw_tools = item.get("allowed_tools")
        allowed_tools: list[str] | None = None
        if isinstance(raw_tools, (list, tuple, set, frozenset)):
            filtered = [str(t) for t in raw_tools if str(t) in _EPH_ALLOWED_TOOLS]
            if filtered:
                allowed_tools = filtered[:MAX_ALLOWED_EPHEMERAL_TOOLS]

        admin_ctx = self._build_admin_ctx(exec_id)
        async with self.session_factory.session(admin_ctx) as session:
            _record, token = await mint_ephemeral_token(
                session,
                workspace_id=ws_id,
                execution_id=exec_id,
                invoking_principal_id=inv_pid,
                agent_principal_id=agent_pid,
                project_id=proj_id,
                allowed_tools=allowed_tools,
                ttl_seconds=ttl_seconds,
            )
            if hasattr(session, "commit"):
                await session.commit()
        return token

    async def _renew_execution_ephemeral_token(
        self,
        execution_id: uuid.UUID,
        token: str,
        timeout_ms: float | None,
    ) -> None:
        """Renew active execution ephemeral token without resetting calls_used."""
        if self.session_factory is None:
            return
        ttl_seconds = resolve_ephemeral_gate_ttl_seconds(timeout_ms)
        admin_ctx = self._build_admin_ctx(execution_id)
        async with self.session_factory.session(admin_ctx) as session:
            await renew_ephemeral_token(
                session,
                token=token,
                ttl_seconds=ttl_seconds,
            )
            if hasattr(session, "commit"):
                await session.commit()

    async def _revoke_execution_ephemeral_tokens(self, execution_id: uuid.UUID) -> int:
        """Immediately revoke all ephemeral MCP tokens bound to execution_id."""
        if self.session_factory is None:
            return 0
        admin_ctx = self._build_admin_ctx(execution_id)
        async with self.session_factory.session(admin_ctx) as session:
            revoked = await revoke_ephemeral_tokens_by_execution(
                session,
                execution_id=execution_id,
            )
            if hasattr(session, "commit"):
                await session.commit()
            return revoked

    async def _revoke_execution_ephemeral_tokens_safe(self, execution_id: uuid.UUID) -> None:
        """Best-effort shield-safe ephemeral token revocation for finally cleanup."""
        try:
            await self._revoke_execution_ephemeral_tokens(execution_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Error revoking ephemeral tokens for execution %s: %s",
                execution_id,
                scrub_text(str(exc)),
            )

    async def record_decision(
        self, execution_id: object, hook_id: object, decision: object
    ) -> None:
        """Forward validated decision to GateCoordinator within an authorized RLS session."""
        if self.session_factory is None:
            return

        admin_ctx = self._build_admin_ctx(execution_id)
        async with self.session_factory.session(admin_ctx) as session:
            await GateCoordinator.record_decision(
                session=session,
                execution_id=execution_id,  # type: ignore[arg-type]
                hook_id=hook_id,  # type: ignore[arg-type]
                decision=decision,  # type: ignore[arg-type]
            )
            await session.commit()

    async def record_failure(
        self,
        execution_id: object,
        hook_id: object,
        code: str,
        *,
        invocation_id: uuid.UUID | str | None = None,
        detail: str | None = None,
    ) -> None:
        """Forward failure or timeout to GateCoordinator within an authorized RLS session."""
        if self.session_factory is None:
            return

        admin_ctx = self._build_admin_ctx(execution_id)
        async with self.session_factory.session(admin_ctx) as session:
            await GateCoordinator.record_failure(
                session=session,
                execution_id=execution_id,  # type: ignore[arg-type]
                hook_id=hook_id,  # type: ignore[arg-type]
                code=code,
                invocation_id=invocation_id,
                detail=detail,
            )
            await session.commit()

    async def record_transcript(
        self,
        execution_id: object,
        hook_id: object,
        transcript_data: dict[str, Any],
    ) -> None:
        """Forward scrubbed gate transcript to GateCoordinator within an authorized RLS session."""
        if self.session_factory is None:
            return
        exec_uuid = _coerce_uuid(execution_id)
        if exec_uuid is None:
            return
        hook_uuid = _coerce_uuid(hook_id)
        admin_ctx = self._build_admin_ctx(execution_id)
        async with self.session_factory.session(admin_ctx) as session:
            await GateCoordinator.record_transcript(
                session=session,
                execution_id=exec_uuid,
                hook_id=hook_uuid,
                transcript_fields=transcript_data,
            )
            await session.commit()

    async def _load_entities(  # noqa: C901, PLR0912, PLR0915
        self, event: object
    ) -> tuple[object, object, object, RepoContext | None, object]:
        """Load execution, issue, agent_def, and metadata from database."""
        payload: dict[str, Any] = (
            event
            if isinstance(event, dict)
            else (
                getattr(event, "payload", {})
                if isinstance(getattr(event, "payload", None), dict)
                else {}
            )
        )
        execution_id_str = str(payload.get("execution_id") or getattr(event, "execution_id", ""))
        hook_id_str = str(payload.get("hook_id") or getattr(event, "hook_id", ""))
        agent_def_id_str = str(
            payload.get("agent_definition_id") or getattr(event, "agent_definition_id", "")
        )

        if self.session_factory is None:
            return (
                payload.get("execution"),
                payload.get("issue"),
                payload.get("agent_def"),
                None,
                payload.get("mcp_urls"),
            )

        exec_uuid = uuid.UUID(execution_id_str) if execution_id_str else None
        ctx_info = self._execution_contexts.get(exec_uuid, {}) if exec_uuid else {}
        ws_id_val = payload.get("workspace_id")
        ws_id = (
            (uuid.UUID(str(ws_id_val)) if ws_id_val else None)
            or ctx_info.get("workspace_id")
            or self.workspace_id
            or uuid.UUID(int=0)
        )
        admin_pid_val = payload.get("admin_principal_id")
        agent_pid_val = payload.get("agent_principal_id")
        p_id = (
            (uuid.UUID(str(admin_pid_val)) if admin_pid_val else None)
            or ctx_info.get("admin_principal_id")
            or self.admin_principal_id
            or (uuid.UUID(str(agent_pid_val)) if agent_pid_val else None)
            or ctx_info.get("agent_principal_id")
            or uuid.UUID(int=0)
        )

        admin_ctx = RLSContext(
            principal_id=p_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=2,
        )
        async with self.session_factory.session(admin_ctx) as session:
            exec_uuid_val = uuid.UUID(execution_id_str) if execution_id_str else None
            hook_uuid_val = uuid.UUID(hook_id_str) if hook_id_str else None
            execution = (
                await session.get(WorkflowTransitionExecution, exec_uuid_val)
                if exec_uuid_val
                else None
            )
            hook = (
                await session.get(WorkflowTransitionHook, hook_uuid_val) if hook_uuid_val else None
            )
            agent_def = (
                await session.get(AgentDefinition, uuid.UUID(agent_def_id_str))
                if agent_def_id_str
                else (
                    await session.get(AgentDefinition, hook.agent_definition_id)
                    if hook and hook.agent_definition_id
                    else None
                )
            )
            issue = await session.get(Issue, execution.issue_id) if execution else None
            project = await session.get(Project, execution.project_id) if execution else None
            from_state = (
                await session.get(WorkflowState, execution.from_state_id) if execution else None
            )
            to_state = (
                await session.get(WorkflowState, execution.to_state_id) if execution else None
            )

            raw_to_name = getattr(to_state, "name", None) if to_state else None
            to_state_name = raw_to_name if isinstance(raw_to_name, str) else "Done"
            raw_to_group = getattr(to_state, "state_group", None) if to_state else None
            to_state_group = raw_to_group if isinstance(raw_to_group, str) else None
            exec_dict: dict[str, Any] = {
                "id": str(execution.id) if execution else execution_id_str,
                "workspace_id": (
                    str(execution.workspace_id)
                    if execution and isinstance(getattr(execution, "workspace_id", None), uuid.UUID)
                    else str(ws_id)
                ),
                "project_id": (
                    str(execution.project_id)
                    if execution and isinstance(getattr(execution, "project_id", None), uuid.UUID)
                    else None
                ),
                "hook_project_id": (
                    str(hook.project_id)
                    if hook and isinstance(getattr(hook, "project_id", None), uuid.UUID)
                    else None
                ),
                "issue_id": (
                    str(execution.issue_id)
                    if execution and isinstance(getattr(execution, "issue_id", None), uuid.UUID)
                    else None
                ),
                "invoking_principal_id": (
                    str(execution.invoking_principal_id)
                    if execution
                    and isinstance(getattr(execution, "invoking_principal_id", None), uuid.UUID)
                    else None
                ),
                "execution_status": (
                    execution.status
                    if execution and isinstance(getattr(execution, "status", None), str)
                    else None
                ),
                "hop_depth": (
                    int(execution.hop_depth)
                    if execution
                    and isinstance(getattr(execution, "hop_depth", None), int)
                    and not isinstance(getattr(execution, "hop_depth", None), bool)
                    else 0
                ),
                "hook_enabled": (
                    bool(hook.is_enabled)
                    if hook and isinstance(getattr(hook, "is_enabled", None), bool)
                    else True
                ),
                "project_key": project.identifier if project else "KAN",
                "from_state": from_state.name if from_state else "Unknown",
                "to_state": to_state_name,
                "to_state_group": to_state_group,
                "actor": str(execution.invoking_principal_id) if execution else "@system",
                "allowed_mutable_fields": (
                    hook.allowed_mutable_fields if hook else ("labels", "priority")
                ),
            }
            issue_dict: dict[str, Any] = {
                "key": (
                    f"{project.identifier}-{issue.sequence_id}"
                    if project and issue
                    else str(issue.id if issue else "")
                ),
                "summary": issue.summary if issue else "",
                "description_markdown": issue.description_markdown if issue else "",
            }
            if issue is not None:
                issue_dict["comments"] = await _load_issue_comments(session, issue.id)
            repo_ctx = (
                await _load_repo_context(session, execution.project_id)
                if execution and agent_def and agent_def.repo_access_mode != "none"
                else None
            )
            base_timeout = resolve_effective_gate_timeout_ms(
                hook_timeout_ms=hook.timeout_ms if hook else None,
                project_default_timeout_ms=project.default_gate_timeout_ms if project else None,
                agent_timeout_ms=agent_def.timeout_ms if agent_def else None,
            )
            agent_dict: dict[str, Any] = {
                "slug": agent_def.slug if agent_def else "agent",
                "agent_principal_id": (
                    str(agent_def.principal_id)
                    if agent_def and isinstance(getattr(agent_def, "principal_id", None), uuid.UUID)
                    else None
                ),
                "agent_workspace_id": (
                    str(agent_def.workspace_id)
                    if agent_def and isinstance(getattr(agent_def, "workspace_id", None), uuid.UUID)
                    else None
                ),
                "agent_project_id": (
                    str(agent_def.project_id)
                    if agent_def and isinstance(getattr(agent_def, "project_id", None), uuid.UUID)
                    else None
                ),
                "harness_kind": agent_def.harness_kind if agent_def else "in_app_sdk",
                "timeout_ms": base_timeout,
                "repo_access_mode": agent_def.repo_access_mode if agent_def else "read-only",
                "cli_binary_allowlist_id": (
                    agent_def.cli_binary_allowlist_id if agent_def else None
                ),
                "model": agent_def.model_id if agent_def else None,
                "model_identifier": agent_def.model_id if agent_def else None,
                "provider_kind": agent_def.provider_kind if agent_def else None,
                "system_instructions_md": (agent_def.system_instructions_md if agent_def else ""),
                "mcp_allowed_tools": (list(agent_def.mcp_allowed_tools or []) if agent_def else []),
                "to_state": to_state_name,
                "to_state_group": to_state_group,
                "reality_checker": bool(
                    getattr(agent_def, "reality_checker", False)
                    or (
                        agent_def is not None
                        and (agent_def.slug or "").strip().lower() in REALITY_CHECKER_SLUGS
                    )
                ),
            }
            is_done_target = (
                to_state_group == "completed" or to_state_name.strip().lower() == "done"
            )
            if is_done_target:
                proof_payload = (
                    await _load_latest_verification_proof(session, issue.id)
                    if issue is not None
                    else None
                )
                if proof_payload is None and isinstance(payload.get("verification_proof"), dict):
                    proof_payload = dict(payload["verification_proof"])
                if proof_payload is not None:
                    exec_dict["verification_proof"] = proof_payload
                    agent_dict["verification_proof"] = proof_payload
            if repo_ctx is not None:
                from kanban.repos.mirror import resolve_mirror_base_dir  # noqa: PLC0415

                agent_dict["allowed_mirror_root"] = str(resolve_mirror_base_dir())

            live_provider = None
            if (
                agent_def
                and agent_def.provider_kind
                and agent_def.provider_kind != "fixture"
                and getattr(agent_def, "harness_kind", "in_app_sdk") != "fixture"
            ):
                provider_stmt = (
                    select(AIProviderConfig)
                    .where(
                        AIProviderConfig.workspace_id == ws_id,
                        AIProviderConfig.provider_kind == agent_def.provider_kind,
                        AIProviderConfig.is_enabled.is_(True),
                    )
                    .order_by(AIProviderConfig.priority.asc())
                    .limit(1)
                )
                prov_res = await session.execute(provider_stmt)
                provider_row = prov_res.scalar_one_or_none()

                if isinstance(provider_row, AIProviderConfig):
                    base_url_val = (provider_row.base_url or "").lower()
                    is_dummy_fixture = (
                        "fixture" in base_url_val
                        or getattr(agent_def, "harness_kind", "") == "fixture"
                    )
                    if not is_dummy_fixture:
                        prov_settings = dict(provider_row.settings_json or {})
                        prov_timeout = prov_settings.get("timeout_ms")
                        if (
                            prov_timeout is not None
                            and not isinstance(prov_timeout, bool)
                            and int(prov_timeout) > 0
                        ):
                            base_timeout = max(1000, min(int(prov_timeout), base_timeout))
                        agent_dict["timeout_ms"] = base_timeout
                        cutoff_s = min(3600.0, max(1.0, float(base_timeout) / 1000.0))

                        api_key_str: str | None = None
                        has_wrapped_key = (
                            provider_row.dek_kid is not None
                            or provider_row.__dict__.get("wrapped_api_key") is not None
                        )
                        if has_wrapped_key:
                            from kanban.ai_config.service import AIProviderConfigService  # noqa: PLC0415

                            secret_rls_ctx = admin_ctx
                            with contextlib.suppress(Exception):
                                svc_rt_res = await session.execute(
                                    text(
                                        "SELECT id FROM principals "
                                        "WHERE workspace_id = :ws "
                                        "  AND principal_type = 'SERVICE_PRINCIPAL' "
                                        "  AND display_name = 'svc-agent-runtime' "
                                        "  AND status = 'ACTIVE' "
                                        "ORDER BY created_at ASC LIMIT 1"
                                    ),
                                    {"ws": ws_id},
                                )
                                svc_rt_pid = svc_rt_res.scalar_one_or_none()
                                if isinstance(svc_rt_pid, uuid.UUID):
                                    secret_rls_ctx = RLSContext(
                                        principal_id=svc_rt_pid,
                                        workspace_id=ws_id,
                                        token_scopes=("session",),
                                        aal_level=2,
                                        read_only=True,
                                    )

                            cfg_svc = AIProviderConfigService(
                                session,
                                secret_session_factory=self.secret_session_factory,
                            )
                            key_bytes: bytearray | bytes | None = None
                            try:
                                key_bytes = await cfg_svc.unwrap_api_key(
                                    provider_row.id,
                                    rls_context=secret_rls_ctx,
                                )
                                api_key_str = key_bytes.decode("utf-8")
                            except Exception as unwrap_err:  # noqa: BLE001
                                logger.warning(
                                    "Could not unwrap API key for provider config %s: %s",
                                    provider_row.id,
                                    unwrap_err,
                                )
                            finally:
                                if isinstance(key_bytes, bytearray):
                                    for idx in range(len(key_bytes)):
                                        key_bytes[idx] = 0

                        from pydantic import HttpUrl, SecretStr  # noqa: PLC0415

                        from agent.providers.registry import build_provider  # noqa: PLC0415

                        p_kind = provider_row.provider_kind.lower()
                        model_list = tuple(
                            provider_row.model_allowlist
                            or ([agent_def.model_id] if agent_def.model_id else ["default"])
                        )

                        prov_num_ctx = _extract_valid_ctx_int(prov_settings.get("num_ctx"))
                        prov_max_ctx = _extract_valid_ctx_int(
                            prov_settings.get("max_context_tokens")
                        )
                        if prov_num_ctx is not None:
                            agent_dict["num_ctx"] = prov_num_ctx
                        if prov_max_ctx is not None:
                            agent_dict["max_context_tokens"] = prov_max_ctx

                        try:
                            if p_kind == "ollama":
                                from agent.providers.ollama import OllamaSettings  # noqa: PLC0415

                                ollama_kwargs: dict[str, Any] = {
                                    "base_url": HttpUrl(
                                        provider_row.base_url or "http://127.0.0.1:11434"
                                    ),
                                    "model_allowlist": model_list,
                                    "read_timeout_s": cutoff_s,
                                    "connect_timeout_s": min(2.0, cutoff_s),
                                }
                                if api_key_str:
                                    ollama_kwargs["api_key"] = SecretStr(api_key_str)
                                if prov_num_ctx is not None:
                                    ollama_kwargs["num_ctx"] = prov_num_ctx
                                if prov_max_ctx is not None:
                                    ollama_kwargs["max_context_tokens"] = prov_max_ctx
                                ollama_settings = OllamaSettings(**ollama_kwargs)
                                live_provider = build_provider("ollama", ollama_settings)
                            elif p_kind == "gemini":
                                from agent.providers.gemini import (  # noqa: PLC0415
                                    GeminiSettings,
                                    infer_gemini_mode,
                                )

                                gemini_base_url = (
                                    HttpUrl(provider_row.base_url)
                                    if provider_row.base_url
                                    else (
                                        HttpUrl("https://generativelanguage.googleapis.com")
                                        if (api_key_str and api_key_str.startswith("AQ."))
                                        else None
                                    )
                                )
                                gemini_mode: Literal[
                                    "vertex", "ai_studio_paid", "vertex_express"
                                ] = infer_gemini_mode(api_key_str, gemini_base_url)
                                gemini_settings = GeminiSettings(
                                    mode=gemini_mode,
                                    api_key=SecretStr(api_key_str) if api_key_str else None,
                                    base_url=gemini_base_url,
                                    model_allowlist=model_list,
                                    timeout_s=cutoff_s,
                                    max_context_tokens=prov_max_ctx,
                                )
                                live_provider = build_provider("gemini", gemini_settings)
                            elif p_kind == "openai":
                                from agent.providers.openai_provider import OpenAISettings  # noqa: PLC0415

                                openai_settings = OpenAISettings(
                                    api_key=SecretStr(api_key_str) if api_key_str else None,
                                    base_url=(
                                        HttpUrl(provider_row.base_url)
                                        if provider_row.base_url
                                        else None
                                    ),
                                    model_allowlist=model_list,
                                    timeout_s=cutoff_s,
                                    max_context_tokens=prov_max_ctx,
                                    residency_tier=provider_row.residency_tier or "openai-zdr-us",
                                )
                                live_provider = build_provider("openai", openai_settings)
                        except Exception as prov_err:  # noqa: BLE001
                            logger.warning(
                                "Could not instantiate live provider %s for gate execution: %s",
                                p_kind,
                                prov_err,
                            )
                            live_provider = None

                        if live_provider is not None:
                            from agent.budget import BudgetEnforcer  # noqa: PLC0415

                            budget_enforcer = BudgetEnforcer(
                                session_factory=self.session_factory,
                                rls_context=admin_ctx,
                            )
                            agent_dict["budget_enforcer"] = budget_enforcer
                            agent_dict["provider"] = live_provider
                            agent_dict["provider_config_id"] = provider_row.id
                            agent_dict["workspace_id"] = ws_id
                            if execution is not None and execution.project_id is not None:
                                agent_dict["project_id"] = execution.project_id

            return exec_dict, issue_dict, agent_dict, repo_ctx, None

    async def poll_once(self) -> int:  # noqa: C901, PLR0912, PLR0915
        """Poll for pending running gate hook invocations with lease claiming and timeout sweep."""
        if self.session_factory is None:
            return 0

        handled = 0
        now = dt.datetime.now(dt.UTC)

        ws_id, admin_pid = await self._resolve_workspace_and_admin()
        bound_ws = ws_id or uuid.UUID(int=0)
        bound_pid = admin_pid or uuid.UUID(int=0)

        # 1. Short read transaction to claim/resolve invocations with
        # ZERO row locks held across dispatch
        admin_ctx = RLSContext(
            principal_id=bound_pid,
            workspace_id=bound_ws,
            token_scopes=("session",),
            aal_level=2,
        )

        expired_candidates: list[dict[str, Any]] = []
        active_candidates: list[dict[str, Any]] = []

        async with self.session_factory.session(admin_ctx) as session:
            # Query ONLY valid status 'running' and hook_kind 'agent_interceptor'
            # via FOR UPDATE SKIP LOCKED
            sweep_stmt = (
                select(WorkflowHookInvocation)
                .where(
                    WorkflowHookInvocation.status == "running",
                    WorkflowHookInvocation.hook_kind == "agent_interceptor",
                    or_(
                        WorkflowHookInvocation.claim_expires_at.is_(None),
                        WorkflowHookInvocation.claim_expires_at <= now,
                        WorkflowHookInvocation.claimed_by_worker == self.worker_id,
                    ),
                )
                .order_by(WorkflowHookInvocation.started_at)
                .limit(50)
                .with_for_update(skip_locked=True)
            )
            raw_candidates = list((await session.execute(sweep_stmt)).scalars().all())

            for inv in raw_candidates:
                inv.claimed_by_worker = self.worker_id
                inv.claim_expires_at = now + dt.timedelta(seconds=self.lease_ttl_s)
            if hasattr(session, "flush"):
                await session.flush()

            for inv in raw_candidates:
                agent_pid = None
                agent_def_id = None
                invoking_pid = None
                project_id = None
                allowed_tools: list[str] | None = None
                hook = None
                project = None
                agent_def = None
                execution_row = None
                provider_timeout_ms = None
                if hasattr(session, "get"):
                    try:
                        execution_row = await session.get(
                            WorkflowTransitionExecution, inv.execution_id
                        )
                        if execution_row is not None:
                            raw_inv_pid = getattr(execution_row, "invoking_principal_id", None)
                            if isinstance(raw_inv_pid, uuid.UUID):
                                invoking_pid = raw_inv_pid
                            raw_exec_proj = getattr(execution_row, "project_id", None)
                            if isinstance(raw_exec_proj, uuid.UUID):
                                project_id = raw_exec_proj
                        hook = await session.get(WorkflowTransitionHook, inv.hook_id)
                        if hook:
                            if project_id is None and isinstance(
                                getattr(hook, "project_id", None), uuid.UUID
                            ):
                                project_id = hook.project_id
                            if hook.project_id is not None:
                                project = await session.get(Project, hook.project_id)
                            if hook.agent_definition_id is not None:
                                agent_def_id = hook.agent_definition_id
                                agent_def = await session.get(
                                    AgentDefinition, hook.agent_definition_id
                                )
                                if agent_def:
                                    raw_agent_pid = getattr(agent_def, "principal_id", None)
                                    if isinstance(raw_agent_pid, uuid.UUID):
                                        agent_pid = raw_agent_pid
                                    raw_mcp_tools = getattr(agent_def, "mcp_allowed_tools", None)
                                    if isinstance(raw_mcp_tools, (list, tuple, set, frozenset)):
                                        allowed_tools = [str(t) for t in raw_mcp_tools]
                                    if agent_def.provider_kind:
                                        prov_stmt = (
                                            select(AIProviderConfig)
                                            .where(
                                                AIProviderConfig.workspace_id == bound_ws,
                                                AIProviderConfig.provider_kind
                                                == agent_def.provider_kind,
                                                AIProviderConfig.is_enabled.is_(True),
                                            )
                                            .order_by(AIProviderConfig.priority.asc())
                                            .limit(1)
                                        )
                                        prov_res = await session.execute(prov_stmt)
                                        provider_row = prov_res.scalar_one_or_none()
                                        if provider_row and provider_row.settings_json:
                                            prov_settings = dict(provider_row.settings_json or {})
                                            prov_timeout = prov_settings.get("timeout_ms")
                                            if (
                                                prov_timeout is not None
                                                and not isinstance(prov_timeout, bool)
                                                and int(prov_timeout) > 0
                                            ):
                                                provider_timeout_ms = max(1000, int(prov_timeout))
                    except (AttributeError, KeyError, TypeError) as exc:
                        logger.debug("Failed resolving hook agent info for sweep: %s", exc)

                timeout_ms = resolve_effective_gate_timeout_ms(
                    hook_timeout_ms=hook.timeout_ms if hook else None,
                    project_default_timeout_ms=project.default_gate_timeout_ms if project else None,
                    agent_timeout_ms=agent_def.timeout_ms if agent_def else None,
                )
                if provider_timeout_ms is not None and provider_timeout_ms > 0:
                    timeout_ms = min(provider_timeout_ms, timeout_ms)

                out_json = getattr(inv, "output_json", None) or {}
                raw_deadline = getattr(inv, "deadline_at", None) or out_json.get("deadline_at")
                if isinstance(raw_deadline, str):
                    try:
                        deadline = dt.datetime.fromisoformat(raw_deadline)
                    except ValueError:
                        deadline = None
                else:
                    deadline = raw_deadline

                if deadline is None and getattr(inv, "started_at", None) is not None:
                    deadline = inv.started_at + dt.timedelta(milliseconds=timeout_ms)

                info = {
                    "invocation_id": inv.id,
                    "execution_id": inv.execution_id,
                    "hook_id": inv.hook_id,
                    "workspace_id": getattr(inv, "workspace_id", bound_ws),
                    "project_id": project_id,
                    "invoking_principal_id": invoking_pid,
                    "agent_definition_id": agent_def_id,
                    "agent_principal_id": agent_pid,
                    "admin_principal_id": bound_pid,
                    "allowed_tools": allowed_tools,
                    "deadline_at": deadline,
                    "started_at": getattr(inv, "started_at", now),
                    "timeout_ms": timeout_ms,
                }
                if deadline is not None and deadline < now:
                    expired_candidates.append(info)
                elif inv.status == "running":
                    active_candidates.append(info)

        # Notice: The read session above is COMMITTED and CLOSED!
        # ZERO row locks are held on PostgreSQL across dispatch!

        # 2. Process expired invocations (GATE_TIMEOUT)
        for item in expired_candidates:
            inv_id = item["invocation_id"]
            exec_id = item["execution_id"]
            hook_id = item["hook_id"]
            if inv_id in self._active_invocations:
                continue

            self._active_invocations.add(inv_id)
            self._execution_contexts[exec_id] = item
            try:
                await self.record_failure(
                    exec_id,
                    hook_id,
                    "GATE_TIMEOUT",
                    invocation_id=inv_id,
                    detail="Async agent gate exceeded deadline_at",
                )
                handled += 1
            except Exception as exc:
                logger.warning("Error recording gate timeout failure: %s", exc, exc_info=True)
            finally:
                self._active_invocations.discard(inv_id)
                self._execution_contexts.pop(exec_id, None)

        # 3. Dispatch active non-expired invocations with in-memory lease guard
        for item in active_candidates:
            inv_id = item["invocation_id"]
            exec_id = item["execution_id"]
            hook_id = item["hook_id"]
            if inv_id in self._active_invocations:
                continue

            self._active_invocations.add(inv_id)
            self._execution_contexts[exec_id] = item
            event = {
                "execution_id": str(exec_id),
                "hook_id": str(hook_id),
                "agent_definition_id": (
                    str(item["agent_definition_id"]) if item.get("agent_definition_id") else ""
                ),
                "workspace_id": str(item["workspace_id"]),
                "agent_principal_id": (
                    str(item["agent_principal_id"]) if item.get("agent_principal_id") else ""
                ),
                "admin_principal_id": (
                    str(item["admin_principal_id"]) if item.get("admin_principal_id") else ""
                ),
                "timeout_ms": item.get("timeout_ms"),
            }
            heartbeat_task: asyncio.Task[None] | None = None
            minted_token: str | None = None
            try:
                minted_token = await self._mint_execution_ephemeral_token(item)
                if minted_token is not None:
                    event["ephemeral_token"] = minted_token
                    self._active_ephemeral_tokens[exec_id] = minted_token

                heartbeat_task = asyncio.create_task(
                    self._heartbeat_lease(
                        invocation_id=inv_id,
                        workspace_id=item["workspace_id"],
                        admin_principal_id=item["admin_principal_id"],
                        deadline_at=item.get("deadline_at"),
                        execution_id=exec_id,
                        ephemeral_token=minted_token,
                        timeout_ms=item.get("timeout_ms"),
                    )
                )

                remaining_s: float | None = None
                deadline = item.get("deadline_at")
                if deadline is not None:
                    curr_now = dt.datetime.now(dt.UTC)
                    remaining_s = (deadline - curr_now).total_seconds()

                if remaining_s is not None and remaining_s <= 0.0:
                    msg = "Gate exceeded deadline_at before dispatch"
                    raise TimeoutError(msg)  # noqa: TRY301

                if remaining_s is not None:
                    await asyncio.wait_for(
                        self.worker.handle_dispatch(event),
                        timeout=remaining_s,
                    )
                else:
                    await self.worker.handle_dispatch(event)
                handled += 1
            except TimeoutError:
                logger.info("Invocation %s timed out against deadline_at", inv_id)
                try:
                    await self.record_failure(
                        exec_id,
                        hook_id,
                        "GATE_TIMEOUT",
                        invocation_id=inv_id,
                        detail="Async agent gate exceeded deadline_at",
                    )
                    handled += 1
                except Exception as exc:
                    logger.warning("Error recording timeout failure: %s", exc, exc_info=True)
            except Exception as exc:
                logger.warning("Error handling gate dispatch: %s", exc, exc_info=True)
            finally:
                if heartbeat_task is not None:
                    heartbeat_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await heartbeat_task
                if minted_token is not None:
                    with contextlib.suppress(asyncio.CancelledError):
                        await asyncio.shield(self._revoke_execution_ephemeral_tokens_safe(exec_id))
                self._active_ephemeral_tokens.pop(exec_id, None)
                self._active_invocations.discard(inv_id)
                self._execution_contexts.pop(exec_id, None)

        return handled

    async def _heartbeat_lease(  # noqa: PLR0913
        self,
        invocation_id: uuid.UUID,
        workspace_id: uuid.UUID,
        admin_principal_id: uuid.UUID,
        deadline_at: dt.datetime | None = None,
        *,
        execution_id: uuid.UUID | None = None,
        ephemeral_token: str | None = None,
        timeout_ms: float | None = None,
    ) -> None:
        """Periodically renew worker claim lease and active ephemeral token."""
        while True:
            await asyncio.sleep(self.heartbeat_interval_s)
            if invocation_id not in self._active_invocations:
                break
            now = dt.datetime.now(dt.UTC)
            if deadline_at is not None and now >= deadline_at:
                logger.debug("Stopping heartbeat for %s: deadline_at exceeded", invocation_id)
                break

            new_expiry = now + dt.timedelta(seconds=self.lease_ttl_s)
            if deadline_at is not None and new_expiry > deadline_at:
                new_expiry = deadline_at

            try:
                if self.session_factory is not None:
                    admin_ctx = RLSContext(
                        principal_id=admin_principal_id,
                        workspace_id=workspace_id,
                        token_scopes=("session",),
                        aal_level=2,
                    )
                    async with self.session_factory.session(admin_ctx) as session:
                        stmt = text(
                            "UPDATE workflow_hook_invocations "
                            "SET claim_expires_at = :new_expiry "
                            "WHERE id = :inv_id "
                            "  AND status = 'running' "
                            "  AND claimed_by_worker = :worker_id"
                        )
                        await session.execute(
                            stmt,
                            {
                                "new_expiry": new_expiry,
                                "inv_id": invocation_id,
                                "worker_id": self.worker_id,
                            },
                        )
                        if hasattr(session, "commit"):
                            await session.commit()
                if ephemeral_token is not None and execution_id is not None:
                    await self._renew_execution_ephemeral_token(
                        execution_id,
                        ephemeral_token,
                        timeout_ms,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Lease heartbeat iteration failed for %s: %s", invocation_id, exc)

    async def run(self, stop_event: asyncio.Event) -> None:
        """Run runner poll loop until stop_event is set."""
        while not stop_event.is_set():
            try:
                await self.poll_once()
            except Exception as exc:
                logger.warning("Gate worker runner poll iteration error: %s", exc, exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval_s)


async def start_gate_worker(
    app: object,
    session_target: RLSSessionFactory | None = None,
    workspace_id: uuid.UUID | None = None,
    admin_principal_id: uuid.UUID | None = None,
    *,
    secret_session_factory: RLSSessionFactory | None = None,
) -> tuple[asyncio.Task[None], asyncio.Event]:
    """Start background gate worker task during application lifespan."""
    stop_event = asyncio.Event()
    sf = session_target
    if sf is None and hasattr(app, "state"):
        sf = getattr(app.state, "session_factory", None)
    secret_sf = secret_session_factory
    if secret_sf is None and hasattr(app, "state"):
        secret_sf = getattr(app.state, "agent_runtime_session_factory", None)
    runner = GateWorkerRunner(
        session_factory=sf,
        workspace_id=workspace_id,
        admin_principal_id=admin_principal_id,
        secret_session_factory=secret_sf,
    )
    task = asyncio.create_task(runner.run(stop_event))
    return task, stop_event


GateRunner = GateWorkerRunner
