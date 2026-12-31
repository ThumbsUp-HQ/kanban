# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Transition engine and synchronous Tier A hook pipeline (KB-P5-17a, S14.1, S14.2)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from sqlalchemy import or_, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from database.models.custom_field import CustomFieldDefinition, IssueCustomFieldValue
from database.models.issues import Issue, IssueAssignee, IssueComment, IssueLabel
from database.models.projects import Project, ProjectLabel, ProjectPriority, WorkflowState
from database.models.wasm_module import ApprovedWasmModule
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from kanban.api.problems import ProblemException, not_found
from kanban.content.normalize import normalize_to_markdown
from kanban.repos.mirror import resolve_mirror_base_dir
from kanban.sandbox.wasm_runner import TierAWasmRunner, WasmRunError, WasmRunLimits
from kanban.security.granular_permissions import GranularPermission, require_permissions
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.issue_keys import resolve_issue_ref
from kanban.settings import get_settings, resolve_air_gap_mode
from kanban.workflows.gate_types import (
    compute_rework_remaining_attempts,
    format_rework_countdown_warning,
    resolve_effective_max_rework_attempts,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256
from kanban.workflows.mutations import apply_field_updates, validate_field_updates

_MAX_DESC_BYTES: Final[int] = 131072
_TRUNC_DESC_CHARS: Final[int] = 65536

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

logger = logging.getLogger(__name__)

SYNC_TOTAL_BUDGET_MS: float = 25.0
MAX_TRANSITION_HOP_DEPTH: Final[int] = 3
COMMITTABLE_GATE_REJECTION_CODES: Final[frozenset[str]] = frozenset(
    {
        "TRANSITION_REJECTED_BY_HOOK",
        "PROVENANCE_ATTESTATION_FAILED",
        "AIR_GAP_EGRESS_BLOCKED",
        "HOOK_MANIFEST_MISMATCH",
        "SYNC_HOOK_BUDGET_EXCEEDED",
        "SYNC_HOOK_OUTPUT_INVALID",
        "HOOK_MUTATION_FORBIDDEN_FIELD",
        "HOOK_MUTATION_NOT_ALLOWED",
        "AGENT_GATE_NOT_CONFIGURED",
    }
)


@dataclass(slots=True)
class TransitionOutcome:
    """Result of requesting a workflow transition."""

    status_code: int = 200
    execution_id: uuid.UUID | None = None
    status: str = "approved"
    state: str | None = None
    to_state_id: uuid.UUID | None = None
    from_state_id: uuid.UUID | None = None
    reason: str | None = None
    hook_name: str | None = None
    error_code: str | None = None
    sync_duration_ms: float = 0.0
    field_updates: dict[str, Any] = field(default_factory=dict)


class AsyncGateDispatcher(Protocol):
    """Protocol for dispatching asynchronous AI/CLI agent transition helpers."""

    async def dispatch(
        self,
        session: AsyncSession,
        execution: WorkflowTransitionExecution,
        hooks: Sequence[WorkflowTransitionHook],
        caller: PrincipalContext,
    ) -> TransitionOutcome:
        """Dispatch async agent gate execution, returning 202 or handling error."""
        ...


class FailClosedAsyncGateDispatcher:
    """Default fallback dispatcher marking execution cancelled.

    Returns 409 AGENT_GATE_NOT_CONFIGURED.
    """

    async def dispatch(
        self,
        session: AsyncSession,
        execution: WorkflowTransitionExecution,
        hooks: Sequence[WorkflowTransitionHook],
        caller: PrincipalContext,
    ) -> TransitionOutcome:
        """Cancel execution and reject with 409 AGENT_GATE_NOT_CONFIGURED (replaced by KB-P5-18)."""
        del hooks, caller
        execution.status = "cancelled"
        execution.completed_at = dt.datetime.now(dt.UTC)
        await session.flush()
        raise ProblemException(
            code="AGENT_GATE_NOT_CONFIGURED",
            status=409,
            title="Agent Gate Not Configured",
            detail="Async agent gate dispatch is not configured on this host (KB-P5-18 required)",
        )


class WasmRunnerProtocol(Protocol):
    """Protocol for synchronously executing WebAssembly modules."""

    def run_sync(
        self,
        wasm_bytes: bytes | bytearray,
        input_bytes: bytes,
        limits: WasmRunLimits | None = None,
    ) -> object:
        """Execute wasm guest synchronously."""
        ...


_WASM_BYTES_CACHE_MAX_ENTRIES: Final[int] = 64
_WASM_BYTES_CACHE_MAX_BYTES: Final[int] = 16 * 1024 * 1024
_WASM_BYTES_CACHE: OrderedDict[tuple[uuid.UUID, bytes], bytes] = OrderedDict()


def invalidate_wasm_bytes_cache(
    workspace_id: uuid.UUID | None = None,
    wasm_module_sha256: bytes | None = None,
) -> int:
    """Evict cached Wasm binaries by workspace and/or sha256 (or all if omitted)."""
    if workspace_id is None and wasm_module_sha256 is None:
        count = len(_WASM_BYTES_CACHE)
        _WASM_BYTES_CACHE.clear()
        return count

    sha_key = bytes(wasm_module_sha256) if wasm_module_sha256 is not None else None
    if workspace_id is not None and sha_key is not None:
        return 1 if _WASM_BYTES_CACHE.pop((workspace_id, sha_key), None) is not None else 0

    keys_to_remove = [
        key
        for key in _WASM_BYTES_CACHE
        if (workspace_id is None or key[0] == workspace_id)
        and (sha_key is None or key[1] == sha_key)
    ]
    for key in keys_to_remove:
        _WASM_BYTES_CACHE.pop(key, None)
    return len(keys_to_remove)


def _cache_wasm_bytes(
    cache_key: tuple[uuid.UUID, bytes],
    wasm_bytes: bytes,
    *,
    max_entries: int = _WASM_BYTES_CACHE_MAX_ENTRIES,
    max_bytes: int = _WASM_BYTES_CACHE_MAX_BYTES,
) -> None:
    """Insert Wasm module bytes into the tenant-isolated bounded LRU cache."""
    if max_entries <= 0 or max_bytes <= 0 or len(wasm_bytes) > max_bytes:
        _WASM_BYTES_CACHE.pop(cache_key, None)
        return
    _WASM_BYTES_CACHE.pop(cache_key, None)
    _WASM_BYTES_CACHE[cache_key] = wasm_bytes
    while len(_WASM_BYTES_CACHE) > max_entries or (
        sum(len(v) for v in _WASM_BYTES_CACHE.values()) > max_bytes
    ):
        _WASM_BYTES_CACHE.popitem(last=False)


def compute_issue_toctou_snapshot_digest_from_parts(
    *,
    description_markdown: str | None,
    summary: str | None,
    editable_custom_fields: Sequence[tuple[uuid.UUID | str, Any]] = (),
    comments: Sequence[
        tuple[uuid.UUID | str, str | None, dt.datetime | None, dt.datetime | None]
    ] = (),
) -> bytes:
    """Compute deterministic 32-byte composite TOCTOU snapshot digest for an issue."""
    desc_sha256 = hashlib.sha256((description_markdown or "").encode("utf-8")).hexdigest()
    summary_sha256 = hashlib.sha256((summary or "").encode("utf-8")).hexdigest()

    cf_canonical = sorted(
        (
            str(field_id),
            json.dumps(value_json, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        )
        for field_id, value_json in editable_custom_fields
    )

    def _iso_utc(ts: dt.datetime | None) -> str | None:
        if ts is None:
            return None
        norm = ts.astimezone(dt.UTC) if ts.tzinfo is not None else ts.replace(tzinfo=dt.UTC)
        return norm.isoformat()

    comments_canonical = sorted(
        (
            str(comment_id),
            hashlib.sha256((body or "").encode("utf-8")).hexdigest(),
            _iso_utc(edited_at),
            _iso_utc(deleted_at),
        )
        for comment_id, body, edited_at, deleted_at in comments
    )

    payload = {
        "v": 1,
        "description_sha256": desc_sha256,
        "summary_sha256": summary_sha256,
        "editable_custom_fields": cf_canonical,
        "comments": comments_canonical,
    }
    canonical_bytes = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(b"kb-issue-toctou-snapshot-v1\x00" + canonical_bytes).digest()


async def compute_issue_toctou_snapshot_digest(
    session: AsyncSession,
    issue: Issue,
) -> bytes:
    """Query active editable custom fields and comments, returning 32-byte composite digest."""
    cf_stmt = (
        select(IssueCustomFieldValue.field_id, IssueCustomFieldValue.value_json)
        .join(
            CustomFieldDefinition,
            CustomFieldDefinition.id == IssueCustomFieldValue.field_id,
        )
        .where(
            IssueCustomFieldValue.issue_id == issue.id,
            CustomFieldDefinition.is_enabled.is_(True),
            CustomFieldDefinition.field_kind == "editable",
        )
    )
    cf_rows = list((await session.execute(cf_stmt)).all())

    comment_stmt = select(
        IssueComment.id,
        IssueComment.body_markdown,
        IssueComment.edited_at,
        IssueComment.deleted_at,
    ).where(IssueComment.issue_id == issue.id)
    comment_rows = list((await session.execute(comment_stmt)).all())

    return compute_issue_toctou_snapshot_digest_from_parts(
        description_markdown=issue.description_markdown,
        summary=issue.summary,
        editable_custom_fields=[(row[0], row[1]) for row in cf_rows],
        comments=[(row[0], row[1], row[2], row[3]) for row in comment_rows],
    )


class TransitionEngine:
    """Synchronous Tier A validator/mutator transition engine and gate coordinator (KB-P5-17a)."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        wasm_runner: WasmRunnerProtocol | None = None,
        async_dispatcher: AsyncGateDispatcher | None = None,
        air_gap_mode: bool | None = None,
    ) -> None:
        """Initialize TransitionEngine bound to session."""
        self.session = session
        self.wasm_runner: WasmRunnerProtocol = wasm_runner or TierAWasmRunner.get_instance()
        if async_dispatcher is None:
            from kanban.workflows.async_gate import AgentGateDispatcher  # noqa: PLC0415

            async_dispatcher = AgentGateDispatcher()
        self.async_dispatcher: AsyncGateDispatcher = async_dispatcher
        self.air_gap_mode = bool(air_gap_mode) or resolve_air_gap_mode(get_settings())

    @classmethod
    async def request_transition(  # noqa: PLR0913, PLR0917
        cls,
        session: AsyncSession,
        issue_key: str,
        to_state: str | uuid.UUID,
        actor: PrincipalContext,
        if_match: str | None = None,
        parent_execution_id: uuid.UUID | None = None,
        comment_markdown: str | None = None,
        *,
        verification_proof: dict[str, Any] | None = None,
        is_complete_work: bool = False,
        wasm_runner: WasmRunnerProtocol | None = None,
        async_dispatcher: AsyncGateDispatcher | None = None,
        air_gap_mode: bool | None = None,
    ) -> TransitionOutcome:
        """Delegate to TransitionEngine instance."""
        engine = cls(
            session,
            wasm_runner=wasm_runner,
            async_dispatcher=async_dispatcher,
            air_gap_mode=air_gap_mode,
        )
        return await engine.execute_transition(
            issue_key=issue_key,
            to_state=to_state,
            actor=actor,
            if_match=if_match,
            parent_execution_id=parent_execution_id,
            comment_markdown=comment_markdown,
            verification_proof=verification_proof,
            is_complete_work=is_complete_work,
        )

    async def execute_transition(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
        self,
        issue_key: str,
        to_state: str | uuid.UUID,
        actor: PrincipalContext,
        if_match: str | None = None,
        parent_execution_id: uuid.UUID | None = None,
        comment_markdown: str | None = None,
        *,
        verification_proof: dict[str, Any] | None = None,
        is_complete_work: bool = False,
    ) -> TransitionOutcome:
        """Execute state transition pipeline under S14.1 / S14.2 invariants."""
        session = self.session

        # 1. Resolve issue and capabilities
        issue = await resolve_issue_ref(session, actor, issue_key)

        caps = await evaluate_capabilities(session, actor, issue.id)
        if Capability.VIEW not in caps or Capability.TRANSITION not in caps:
            not_found()

        await require_permissions(
            session,
            actor,
            issue.workspace_id,
            {
                GranularPermission.ISSUE_TRANSITION.value,
                GranularPermission.FIELD_MODIFY_STATE.value,
            },
            project_id=issue.project_id,
            object_readable=True,
        )

        # Lock issue row
        locked_stmt = (
            select(Issue)
            .where(Issue.id == issue.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        locked_issue = (await session.execute(locked_stmt)).scalar_one_or_none()
        if locked_issue is None:  # pragma: no cover
            not_found()
        issue = locked_issue

        # Description ETag check (If-Match accepts composite compute_issue_etag
        # or backward-compatible description_sha256)
        current_sha256_hex = issue.description_sha256.hex() if issue.description_sha256 else ""
        from kanban.services.issues import serialize_issue  # noqa: PLC0415

        current_serialized = await serialize_issue(session, actor, issue)
        current_etag = current_serialized.etag or f'"{current_sha256_hex}"'
        current_etag_hex = current_etag.strip('"')

        if if_match is not None:
            raw_etag = if_match.strip()
            if raw_etag.startswith(("W/", "w/")):
                raise ProblemException(
                    code="PRECONDITION_FAILED",
                    status=412,
                    title="Precondition Failed",
                    detail="Weak ETags are not permitted in If-Match headers",
                    current_etag=current_etag,
                )
            client_hex = raw_etag.strip('"')
            if not client_hex or client_hex.lower() not in (
                current_etag_hex.lower(),
                current_sha256_hex.lower(),
            ):
                raise ProblemException(
                    code="PRECONDITION_FAILED",
                    status=412,
                    title="Precondition Failed",
                    detail="Current description ETag does not match If-Match header",
                    current_etag=current_etag,
                )

        if issue.pending_transition_exec_id is not None:
            raise ProblemException(
                code="TRANSITION_PENDING",
                status=409,
                title="Transition Pending",
                detail="A transition execution is already pending on this issue",
            )

        # Resolve target state
        target_state = await self._resolve_target_state(session, issue.project_id, to_state)
        from_state = await session.get(WorkflowState, issue.state_id)
        if from_state is None:  # pragma: no cover
            raise ProblemException(
                code="INVALID_STATE",
                status=422,
                title="Invalid State",
                detail="Current issue state could not be found",
            )

        # Agent completed state bypass guard (KB-P3-GATE-ENFORCE Problem 4)
        if (
            not is_complete_work
            and target_state.state_group == "completed"
            and actor.is_agent_or_mcp_caller
        ):
            raise ProblemException(
                code="USE_COMPLETE_WORK",
                status=422,
                title="Use Complete Work",
                detail=(
                    "Agents and MCP callers must complete issues using the "
                    "complete_work tool or canonical completion flow"
                ),
            )

        # Rework loop circuit breaker guard (Problem 2, KAN-71)
        if issue.rework_tripped_at is not None and actor.is_agent_or_mcp_caller:
            raise ProblemException(
                code="REWORK_LOOP_LIMIT_EXCEEDED",
                status=409,
                title="Rework Loop Limit Exceeded",
                detail=(
                    "Agent-initiated transitions are blocked because the rework loop limit "
                    "has been exceeded on this issue. "
                    "A human user must intervene or reset the breaker."
                ),
            )

        # 2. Hop depth calculation
        hop_depth = 0
        if parent_execution_id is not None:
            parent = await session.get(WorkflowTransitionExecution, parent_execution_id)
            if parent is None:
                raise ProblemException(
                    code="INVALID_PARENT_EXECUTION",
                    status=422,
                    title="Invalid Parent Execution",
                    detail="parent_execution_id not found",
                )
            hop_depth = parent.hop_depth + 1

        if hop_depth > MAX_TRANSITION_HOP_DEPTH:
            raise ProblemException(
                code="HOP_DEPTH_EXCEEDED",
                status=422,
                title="Hop Depth Exceeded",
                detail=f"Transition hop depth exceeds maximum limit of {MAX_TRANSITION_HOP_DEPTH}",
            )

        # 3. Insert execution record with composite TOCTOU snapshot digest
        issue_body_sha256 = await compute_issue_toctou_snapshot_digest(session, issue)

        execution = WorkflowTransitionExecution(
            id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
            workspace_id=issue.workspace_id,
            project_id=issue.project_id,
            issue_id=issue.id,
            invoking_principal_id=actor.principal_id,
            from_state_id=issue.state_id,
            to_state_id=target_state.id,
            status="running_sync",
            hop_depth=hop_depth,
            issue_body_sha256_snapshot=issue_body_sha256,
        )
        session.add(execution)
        try:
            await session.flush()
        except (IntegrityError, DBAPIError) as exc:
            if "wte_one_pending" in str(exc).lower():
                raise ProblemException(
                    code="TRANSITION_PENDING",
                    status=409,
                    title="Transition Pending",
                    detail="A transition execution is already pending on this issue",
                ) from exc
            raise

        # Set transaction-local execution ID for DB guard trigger
        await session.execute(
            text("SELECT set_config('app.transition_exec_id', :val, true)"),
            {"val": str(execution.id)},
        )

        # 4. Load enabled hooks ordered sort_rank COLLATE "C", id
        hooks_stmt = (
            select(WorkflowTransitionHook)
            .where(
                WorkflowTransitionHook.project_id == issue.project_id,
                WorkflowTransitionHook.to_state_id == target_state.id,
                WorkflowTransitionHook.is_enabled.is_(True),
                or_(
                    WorkflowTransitionHook.from_state_id == issue.state_id,
                    WorkflowTransitionHook.from_state_id.is_(None),
                ),
            )
            .order_by(WorkflowTransitionHook.sort_rank.collate("C"), WorkflowTransitionHook.id)
        )
        hooks = list((await session.execute(hooks_stmt)).scalars().all())

        sync_hooks = [h for h in hooks if h.hook_kind in ("sync_validator", "sync_mutator")]
        agent_hooks = [h for h in hooks if h.hook_kind == "agent_interceptor"]
        deterministic_hooks = [
            h
            for h in hooks
            if h.hook_kind in ("commit_signature", "ci_check_run", "slsa_provenance")
        ]

        # 4b. Execute deterministic non-LLM workflow gates
        if deterministic_hooks:
            await self._evaluate_deterministic_gates(
                session=session,
                issue=issue,
                execution=execution,
                hooks=deterministic_hooks,
                verification_proof=verification_proof,
            )

        # 5. Build hook input payload
        hook_input_dict = await self._build_hook_input(
            session=session,
            issue=issue,
            from_state=from_state,
            to_state=target_state,
            actor=actor,
            verification_proof=verification_proof,
        )
        hook_input_bytes = json.dumps(hook_input_dict, sort_keys=True).encode("utf-8")

        # Execute Tier A synchronous hook pipeline within 25ms cumulative Wasm execution budget
        cumulative_wasm_ms: float = 0.0
        # Buffer validated sync_mutator updates until all sync & async gates approve (SEC-SNDBX-009)
        pending_mutator_updates: list[dict[str, Any]] = []

        for hook in sync_hooks:
            # Recompute manifest SHA-256 for runtime tamper check
            recomputed_hash = compute_hook_manifest_sha256(
                hook_kind=hook.hook_kind,
                wasm_module_sha256=hook.wasm_module_sha256,
                agent_definition_id=hook.agent_definition_id,
                allowed_mutable_fields=hook.allowed_mutable_fields,
                failure_policy=hook.failure_policy,
                from_state_id=hook.from_state_id,
                to_state_id=hook.to_state_id,
            )
            if recomputed_hash != hook.manifest_sha256:
                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="error",
                    error_code="HOOK_MANIFEST_MISMATCH",
                    duration_us=0,
                )
                execution.status = "rejected"
                execution.verdict_json = {
                    "decision": "reject",
                    "reason": f"Cryptographic manifest mismatch on hook '{hook.name}'",
                }
                execution.completed_at = dt.datetime.now(dt.UTC)
                await session.flush()
                raise ProblemException(
                    code="HOOK_MANIFEST_MISMATCH",
                    status=422,
                    title="Hook Manifest Mismatch",
                    detail=f"Cryptographic manifest mismatch on hook '{hook.name}'",
                    extra={"hook_name": hook.name},
                )

            # Check remaining 25ms cumulative Wasm budget
            elapsed_ms = cumulative_wasm_ms
            remaining_ms = SYNC_TOTAL_BUDGET_MS - elapsed_ms
            if remaining_ms <= 0.0:
                await self._handle_hook_failure(
                    session=session,
                    issue=issue,
                    execution=execution,
                    hook=hook,
                    error_code="SYNC_HOOK_BUDGET_EXCEEDED",
                    detail=f"Sync hook budget of {SYNC_TOTAL_BUDGET_MS}ms exceeded",
                    duration_us=int(elapsed_ms * 1000),
                    target_state=target_state,
                )
                continue

            # Fetch wasm module bytes
            wasm_bytes = await self._fetch_wasm_bytes(
                session, issue.workspace_id, hook.wasm_module_sha256
            )
            if wasm_bytes is None:
                await self._handle_hook_failure(
                    session=session,
                    issue=issue,
                    execution=execution,
                    hook=hook,
                    error_code="SYNC_HOOK_OUTPUT_INVALID",
                    detail="Approved wasm module binary not found",
                    duration_us=0,
                    target_state=target_state,
                )
                continue

            # Execute guest wasm synchronously
            t0 = time.perf_counter()
            timeout_int = max(1, int(remaining_ms))
            limits = WasmRunLimits(timeout_ms=min(500, timeout_int))
            try:
                res = self.wasm_runner.run_sync(wasm_bytes, hook_input_bytes, limits=limits)
                raw_dur_ms = getattr(res, "duration_ms", None)
                hook_ms = (
                    float(raw_dur_ms)
                    if isinstance(raw_dur_ms, (int, float))
                    else (time.perf_counter() - t0) * 1000.0
                )
                cumulative_wasm_ms += hook_ms
                duration_us = max(1, int(hook_ms * 1_000.0))
                output_raw = (
                    getattr(res, "output_bytes", res) if hasattr(res, "output_bytes") else res
                )
                output_str = (
                    output_raw.decode("utf-8")
                    if isinstance(output_raw, (bytes, bytearray))
                    else str(output_raw)
                )
                output_json = json.loads(output_str)
                if not isinstance(output_json, dict):
                    msg = "Output must be a JSON object"
                    raise TypeError(msg)  # noqa: TRY301
            except WasmRunError as ex:
                hook_ms = (time.perf_counter() - t0) * 1000.0
                cumulative_wasm_ms += hook_ms
                duration_us = max(1, int(hook_ms * 1_000.0))
                err_code = (
                    "SYNC_HOOK_BUDGET_EXCEEDED"
                    if ex.code in ("SCRIPT_TIMEOUT", "SCRIPT_FUEL_EXHAUSTED")
                    else "SYNC_HOOK_OUTPUT_INVALID"
                )
                await self._handle_hook_failure(
                    session=session,
                    issue=issue,
                    execution=execution,
                    hook=hook,
                    error_code=err_code,
                    detail=ex.message,
                    duration_us=duration_us,
                    target_state=target_state,
                )
                continue
            except Exception as ex:  # noqa: BLE001
                duration_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                await self._handle_hook_failure(
                    session=session,
                    issue=issue,
                    execution=execution,
                    hook=hook,
                    error_code="SYNC_HOOK_OUTPUT_INVALID",
                    detail=f"Hook execution failed: {ex}",
                    duration_us=duration_us,
                    target_state=target_state,
                )
                continue

            # Evaluate guest decision
            is_allow = (
                output_json.get("verdict") == "allow"
                or output_json.get("decision") == "allow"
                or output_json.get("allowed") is True
                or output_json.get("allow") is True
            )
            is_reject = (
                output_json.get("verdict") == "reject"
                or output_json.get("decision") == "reject"
                or output_json.get("allowed") is False
                or output_json.get("allow") is False
            )

            if not (is_allow or is_reject):
                await self._handle_hook_failure(
                    session=session,
                    issue=issue,
                    execution=execution,
                    hook=hook,
                    error_code="SYNC_HOOK_OUTPUT_INVALID",
                    detail="Hook returned output without valid decision or allowed field",
                    duration_us=duration_us,
                    target_state=target_state,
                )
                continue

            if is_reject:
                project = await session.get(Project, issue.project_id)
                project_default_rework = (
                    getattr(project, "default_max_rework_attempts", None)
                    if project is not None
                    else None
                )
                max_rework = resolve_effective_max_rework_attempts(
                    hook_max=getattr(hook, "max_rework_attempts", None),
                    project_default=project_default_rework,
                )
                now = dt.datetime.now(dt.UTC)
                if max_rework > 0:
                    issue.rework_rejection_streak = (issue.rework_rejection_streak or 0) + 1
                    if issue.rework_rejection_streak >= max_rework:
                        issue.rework_tripped_at = now
                    is_tripped = issue.rework_tripped_at is not None
                    rework_warning = format_rework_countdown_warning(
                        issue.rework_rejection_streak,
                        max_rework,
                        is_tripped=is_tripped,
                    )
                else:
                    is_tripped = False
                    rework_warning = None

                rework_streak = int(issue.rework_rejection_streak or 0)
                rework_remaining = compute_rework_remaining_attempts(
                    rework_streak,
                    max_rework,
                    is_tripped=is_tripped,
                )
                rework_tripped_iso = (
                    issue.rework_tripped_at.isoformat()
                    if issue.rework_tripped_at is not None
                    else None
                )

                raw_reason = str(output_json.get("reason") or "Transition rejected by hook")
                clean_reason = raw_reason.strip()[:2000]
                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="rejected",
                    error_code=None,
                    output_json={
                        "decision": "reject",
                        "reason": clean_reason,
                        "rework_rejection_streak": rework_streak,
                        "rework_max_attempts": max_rework,
                        "rework_remaining_attempts": rework_remaining,
                        "rework_tripped_at": rework_tripped_iso,
                        "rework_warning": rework_warning,
                    },
                    duration_us=duration_us,
                )
                execution.status = "rejected"
                execution.verdict_json = {
                    "decision": "reject",
                    "reason": clean_reason,
                    "rework_rejection_streak": rework_streak,
                    "rework_max_attempts": max_rework,
                    "rework_remaining_attempts": rework_remaining,
                    "rework_tripped_at": rework_tripped_iso,
                    "rework_warning": rework_warning,
                }
                execution.completed_at = now
                await session.flush()
                extra_payload: dict[str, Any] = {
                    "hook_name": hook.name,
                    "reason": clean_reason,
                    "rework_rejection_streak": rework_streak,
                    "rework_max_attempts": max_rework,
                    "rework_remaining_attempts": rework_remaining,
                    "rework_tripped_at": rework_tripped_iso,
                }
                if rework_warning is not None:
                    extra_payload["rework_warning"] = rework_warning
                raise ProblemException(
                    code="TRANSITION_REJECTED_BY_HOOK",
                    status=422,
                    title="Transition Rejected by Hook",
                    detail=clean_reason,
                    extra=extra_payload,
                )

            # Mutator field_updates validation and application
            if hook.hook_kind == "sync_mutator" and "field_updates" in output_json:
                field_updates = output_json.get("field_updates")
                if isinstance(field_updates, dict) and field_updates:
                    try:
                        validate_field_updates(hook.allowed_mutable_fields, field_updates)
                    except ProblemException:
                        is_completed_target = target_state.state_group == "completed"
                        if hook.failure_policy == "fail_open_warn" and not is_completed_target:
                            await self._record_invocation(
                                session=session,
                                workspace_id=issue.workspace_id,
                                execution_id=execution.id,
                                hook=hook,
                                status="error",
                                error_code="HOOK_MUTATION_NOT_ALLOWED",
                                duration_us=duration_us,
                            )
                            await record_activity(
                                session=session,
                                workspace_id=issue.workspace_id,
                                object_id=issue.id,
                                actor_principal_id=actor.principal_id,
                                event_type=ActivityEventType.HOOK_FAIL_OPEN_WARN,
                                payload={
                                    "hook_name": hook.name,
                                    "error": "HOOK_MUTATION_NOT_ALLOWED",
                                },
                            )
                            continue
                        await self._record_invocation(
                            session=session,
                            workspace_id=issue.workspace_id,
                            execution_id=execution.id,
                            hook=hook,
                            status="error",
                            error_code="HOOK_MUTATION_NOT_ALLOWED",
                            duration_us=duration_us,
                        )
                        execution.status = "rejected"
                        execution.completed_at = dt.datetime.now(dt.UTC)
                        await session.flush()
                        raise

                    pending_mutator_updates.append(dict(field_updates))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="mutated",
                        output_json=output_json,
                        duration_us=duration_us,
                    )
                    continue

            # Strip any unsolicited field_updates from non-mutator outputs before persisting
            recorded_output = (
                {k: v for k, v in output_json.items() if k != "field_updates"}
                if hook.hook_kind != "sync_mutator" and "field_updates" in output_json
                else output_json
            )
            # Standard allowed validator/mutator outcome
            await self._record_invocation(
                session=session,
                workspace_id=issue.workspace_id,
                execution_id=execution.id,
                hook=hook,
                status="allowed",
                output_json=recorded_output,
                duration_us=duration_us,
            )

        sync_duration_ms = cumulative_wasm_ms

        # 6. Check for asynchronous agent interceptors
        if agent_hooks:
            return await self.async_dispatcher.dispatch(session, execution, agent_hooks, actor)

        # 7. No async gates: apply buffered mutator updates atomically and commit state change
        applied_field_updates: dict[str, Any] = {}
        if pending_mutator_updates:
            async with session.begin_nested():
                for buffered_updates in pending_mutator_updates:
                    await apply_field_updates(session, issue, buffered_updates, actor)
                    applied_field_updates.update(buffered_updates)

        old_state_id = issue.state_id
        issue.state_id = target_state.id
        execution.status = "approved"
        execution.completed_at = dt.datetime.now(dt.UTC)

        # Reset rework circuit breaker on successful human transition
        if not actor.is_agent_or_mcp_caller:
            issue.rework_rejection_streak = 0
            issue.rework_tripped_at = None

        if comment_markdown:
            norm_comment = normalize_to_markdown(comment_markdown)
            if norm_comment:
                comment = IssueComment(
                    workspace_id=issue.workspace_id,
                    issue_id=issue.id,
                    author_id=actor.principal_id,
                    body_markdown=norm_comment,
                )
                session.add(comment)

        await session.flush()

        for sh in [*deterministic_hooks, *sync_hooks]:
            await record_activity(
                session=session,
                workspace_id=issue.workspace_id,
                object_id=issue.id,
                actor_principal_id=actor.principal_id,
                event_type=ActivityEventType.SYNC_HOOK_APPROVED,
                payload={
                    "hook_name": sh.name,
                    "hook_kind": sh.hook_kind,
                    "harness": f"sync:{sh.hook_kind}",
                    "execution_id": str(execution.id),
                    "tool_call_count": 1,
                    "has_transcript": True,
                    "transcript_url": (
                        f"/api/v1/issues/{issue.id}/gate-executions/{execution.id}/transcript"
                    ),
                },
            )

        await record_activity(
            session=session,
            workspace_id=issue.workspace_id,
            object_id=issue.id,
            actor_principal_id=actor.principal_id,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            payload={
                "from_state_id": str(old_state_id),
                "to_state_id": str(target_state.id),
                "from_state": from_state.name,
                "to_state": target_state.name,
            },
        )

        return TransitionOutcome(
            status_code=200,
            execution_id=execution.id,
            status="approved",
            state=target_state.name,
            to_state_id=target_state.id,
            from_state_id=old_state_id,
            sync_duration_ms=sync_duration_ms,
            field_updates=applied_field_updates,
        )

    async def _resolve_target_state(
        self,
        session: AsyncSession,
        project_id: uuid.UUID,
        to_state: str | uuid.UUID,
    ) -> WorkflowState:
        """Resolve destination WorkflowState by UUID or exact name."""
        if isinstance(to_state, uuid.UUID):
            st = await session.get(WorkflowState, to_state)
            if st is not None and st.project_id == project_id:
                return st
        elif isinstance(to_state, str):
            state_str = to_state.strip()
            try:
                state_uuid = uuid.UUID(state_str)
                st = await session.get(WorkflowState, state_uuid)
                if st is not None and st.project_id == project_id:
                    return st
            except ValueError:
                pass

            stmt = select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.name.ilike(state_str),
            )
            found = (await session.execute(stmt)).scalar_one_or_none()
            if found is not None:
                return found

        raise ProblemException(
            code="INVALID_STATE",
            status=422,
            title="Invalid State",
            detail=f"Target state '{to_state}' does not exist in this project",
        )

    async def _fetch_wasm_bytes(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        wasm_module_sha256: bytes | None,
    ) -> bytes | None:
        """Query approved wasm module binary by (workspace_id, sha256) with bounded LRU caching.

        Verifies active workspace ApprovedWasmModule existence on cache hits so
        revoked or cross-tenant modules always fail closed.
        """
        if wasm_module_sha256 is None:
            return None
        sha_bytes = bytes(wasm_module_sha256)
        cache_key = (workspace_id, sha_bytes)
        cached = _WASM_BYTES_CACHE.get(cache_key)
        if cached is not None:
            active_stmt = select(ApprovedWasmModule.id).where(
                ApprovedWasmModule.workspace_id == workspace_id,
                ApprovedWasmModule.sha256 == sha_bytes,
            )
            active_id = (await session.execute(active_stmt)).scalar_one_or_none()
            if active_id is not None:
                _WASM_BYTES_CACHE.move_to_end(cache_key)
                return cached
            _WASM_BYTES_CACHE.pop(cache_key, None)
            return None

        stmt = select(ApprovedWasmModule.wasm_bytes).where(
            ApprovedWasmModule.workspace_id == workspace_id,
            ApprovedWasmModule.sha256 == sha_bytes,
        )
        res = (await session.execute(stmt)).scalar_one_or_none()
        if res is None:
            return None
        wasm_bytes = bytes(res)
        _cache_wasm_bytes(cache_key, wasm_bytes)
        return wasm_bytes

    async def _handle_hook_failure(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        issue: Issue,
        execution: WorkflowTransitionExecution,
        hook: WorkflowTransitionHook,
        error_code: str,
        detail: str,
        duration_us: int,
        *,
        target_state: WorkflowState | None = None,
    ) -> None:
        """Handle synchronous hook budget, execution, or validation failure."""
        resolved_target = target_state or await session.get(WorkflowState, execution.to_state_id)
        is_completed_target = (
            resolved_target is not None and resolved_target.state_group == "completed"
        )
        if hook.failure_policy == "fail_open_warn" and not is_completed_target:
            await self._record_invocation(
                session=session,
                workspace_id=issue.workspace_id,
                execution_id=execution.id,
                hook=hook,
                status="error",
                error_code=error_code,
                duration_us=duration_us,
            )
            await record_activity(
                session=session,
                workspace_id=issue.workspace_id,
                object_id=issue.id,
                actor_principal_id=execution.invoking_principal_id,
                event_type=ActivityEventType.HOOK_FAIL_OPEN_WARN,
                payload={"hook_name": hook.name, "error_code": error_code, "detail": detail},
            )
            return

        await self._record_invocation(
            session=session,
            workspace_id=issue.workspace_id,
            execution_id=execution.id,
            hook=hook,
            status="error",
            error_code=error_code,
            duration_us=duration_us,
        )
        execution.status = "rejected"
        execution.completed_at = dt.datetime.now(dt.UTC)
        await session.flush()
        raise ProblemException(
            code=error_code,
            status=422,
            title="Sync Hook Error",
            detail=detail,
            extra={"hook_name": hook.name},
        )

    async def _record_invocation(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        execution_id: uuid.UUID,
        hook: WorkflowTransitionHook,
        status: str,
        error_code: str | None = None,
        output_json: dict[str, Any] | None = None,
        duration_us: int | None = None,
    ) -> None:
        """Persist a single WorkflowHookInvocation row and its sync/provenance transcript."""
        inv = WorkflowHookInvocation(
            id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
            workspace_id=workspace_id,
            execution_id=execution_id,
            hook_id=hook.id,
            hook_kind=hook.hook_kind,
            status=status,
            error_code=error_code,
            output_json=output_json,
            duration_us=duration_us,
            completed_at=dt.datetime.now(dt.UTC),
        )
        session.add(inv)
        await session.flush()

        if hook.hook_kind in (
            "sync_validator",
            "sync_mutator",
            "commit_signature",
            "ci_check_run",
            "slsa_provenance",
        ):
            execution = await session.get(WorkflowTransitionExecution, execution_id)
            if execution is not None:
                from kanban.workflows.transcripts import persist_sync_hook_transcript  # noqa: PLC0415

                reason = ""
                if isinstance(output_json, dict):
                    reason = str(output_json.get("reason") or output_json.get("decision") or "")
                summary = reason or f"Sync hook '{hook.name}' ({hook.hook_kind}) -> {status}"
                if error_code:
                    summary = f"{error_code}: {summary}"
                outcome_map = {
                    "allowed": "approved",
                    "mutated": "approved",
                    "rejected": "rejected",
                    "error": "error",
                    "timed_out": "timed_out",
                    "skipped": "skipped",
                }
                await persist_sync_hook_transcript(
                    session,
                    workspace_id=workspace_id,
                    project_id=execution.project_id,
                    issue_id=execution.issue_id,
                    execution_id=execution_id,
                    invocation_id=inv.id,
                    hook_id=hook.id,
                    hook_name=hook.name,
                    hook_kind=hook.hook_kind,
                    outcome_status=outcome_map.get(status, status),
                    duration_ms=max(0, int((duration_us or 0) / 1000)),
                    summary_text=summary,
                    output_payload=output_json,
                    error_code=error_code,
                )
                target_st = await session.get(WorkflowState, execution.to_state_id)
                is_completed_target = target_st is not None and target_st.state_group == "completed"
                if status == "rejected" or (
                    status == "error"
                    and (hook.failure_policy != "fail_open_warn" or is_completed_target)
                ):
                    await record_activity(
                        session=session,
                        workspace_id=workspace_id,
                        object_id=execution.issue_id,
                        actor_principal_id=execution.invoking_principal_id,
                        event_type=ActivityEventType.SYNC_HOOK_REJECTED,
                        payload={
                            "hook_name": hook.name,
                            "hook_kind": hook.hook_kind,
                            "reason": summary,
                            "execution_id": str(execution_id),
                            "tool_call_count": 1,
                            "has_transcript": True,
                            "transcript_url": (
                                f"/api/v1/issues/{execution.issue_id}"
                                f"/gate-executions/{execution_id}/transcript"
                            ),
                        },
                    )

    async def _build_hook_input(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        issue: Issue,
        from_state: WorkflowState,
        to_state: WorkflowState,
        actor: PrincipalContext,
        verification_proof: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Construct the kb-sync-hook-input/v1 JSON input payload."""
        prio = await session.get(ProjectPriority, issue.priority_id)
        prio_slug = prio.slug if prio else "normal"

        labels_stmt = (
            select(ProjectLabel.name)
            .join(IssueLabel, IssueLabel.label_id == ProjectLabel.id)
            .where(IssueLabel.issue_id == issue.id)
        )
        labels = list((await session.execute(labels_stmt)).scalars().all())

        assignees_stmt = select(IssueAssignee).where(IssueAssignee.issue_id == issue.id)
        assignees = list((await session.execute(assignees_stmt)).scalars().all())
        assignees_list: list[str] = [
            str(a.principal_id) if a.principal_id else (a.free_text_assignee or "")
            for a in assignees
        ]

        # Fetch recent non-deleted comments (KB-P3-GATE-ENFORCE Problem 3)
        comments_stmt = (
            select(IssueComment)
            .where(IssueComment.issue_id == issue.id, IssueComment.deleted_at.is_(None))
            .order_by(IssueComment.created_at.desc())
            .limit(10)
        )
        comment_rows = list((await session.execute(comments_stmt)).scalars().all())
        comments_list: list[dict[str, Any]] = [
            {
                "id": str(c.id),
                "author_id": str(c.author_id),
                "body_markdown": (c.body_markdown or "")[:16384],
                "created_at": c.created_at.isoformat(),
            }
            for c in reversed(comment_rows)
        ]

        # Fetch project identifier for issue key
        proj_ident = (
            await session.execute(select(Project.identifier).where(Project.id == issue.project_id))
        ).scalar_one_or_none()
        issue_key = f"{proj_ident}-{issue.sequence_id}" if proj_ident else str(issue.id)

        desc = issue.description_markdown or ""
        # Cap description if needed to fit 256 KiB Wasm input limit
        if len(desc.encode("utf-8")) > _MAX_DESC_BYTES:
            desc = desc[:_TRUNC_DESC_CHARS]

        return {
            "contract": "kb-sync-hook-input/v1",
            "schema": "kb-sync-hook-input/v1",
            "issue": {
                "id": str(issue.id),
                "key": issue_key,
                "summary": issue.summary,
                "description_markdown": desc,
                "priority": prio_slug,
                "labels": labels,
                "assignees": assignees_list,
                "comments": comments_list,
                "verification_proof": verification_proof,
                "custom_fields": {},
            },
            "transition": {
                "from_state": {"id": str(from_state.id), "name": from_state.name},
                "to_state": {"id": str(to_state.id), "name": to_state.name},
            },
            "actor": {
                "principal_id": str(actor.principal_id),
                "role": "MEMBER",
            },
        }

    async def _evaluate_deterministic_gates(  # noqa: C901, PLR0912, PLR0915
        self,
        session: AsyncSession,
        issue: Issue,
        execution: WorkflowTransitionExecution,
        hooks: Sequence[WorkflowTransitionHook],
        verification_proof: dict[str, Any] | None,
    ) -> None:
        """Evaluate deterministic non-LLM workflow gates."""
        proof = verification_proof or {}

        for hook in hooks:
            t0 = time.perf_counter()
            recomputed_hash = compute_hook_manifest_sha256(
                hook_kind=hook.hook_kind,
                wasm_module_sha256=hook.wasm_module_sha256,
                agent_definition_id=hook.agent_definition_id,
                allowed_mutable_fields=hook.allowed_mutable_fields,
                failure_policy=hook.failure_policy,
                from_state_id=hook.from_state_id,
                to_state_id=hook.to_state_id,
            )
            if recomputed_hash != hook.manifest_sha256:
                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="error",
                    error_code="HOOK_MANIFEST_MISMATCH",
                    duration_us=0,
                )
                execution.status = "rejected"
                execution.verdict_json = {
                    "decision": "reject",
                    "reason": f"Cryptographic manifest mismatch on hook '{hook.name}'",
                }
                execution.completed_at = dt.datetime.now(dt.UTC)
                await session.flush()
                raise ProblemException(
                    code="HOOK_MANIFEST_MISMATCH",
                    status=422,
                    title="Hook Manifest Mismatch",
                    detail=f"Cryptographic manifest mismatch on hook '{hook.name}'",
                    extra={"hook_name": hook.name},
                )

            if hook.hook_kind == "commit_signature":
                from database.models.repo_binding import (  # noqa: PLC0415
                    CommitAttestation,
                    ProjectRepoBinding,
                )
                from kanban.repos.signature_verifier import (  # noqa: PLC0415
                    verify_commit_signature,
                )

                repo_stmt = (
                    select(ProjectRepoBinding)
                    .where(ProjectRepoBinding.project_id == issue.project_id)
                    .limit(1)
                )
                repo_binding = (await session.execute(repo_stmt)).scalar_one_or_none()

                commit_sha = (
                    proof.get("head_sha")
                    or proof.get("commit_sha")
                    or (repo_binding.last_fetched_commit if repo_binding else None)
                )

                if not repo_binding or not commit_sha:
                    dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "commit_signature",
                        "reason": (
                            "Missing repository binding or commit SHA for commit_signature gate"
                        ),
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail="Missing repository binding or commit SHA for commit_signature gate",
                        extra={"gate": "commit_signature"},
                    )

                sig_res = await verify_commit_signature(
                    Path(
                        f"{resolve_mirror_base_dir()}/{repo_binding.workspace_id}/{repo_binding.id}.git"
                    ),
                    str(commit_sha),
                    ssh_allowed_signers=repo_binding.ssh_allowed_signers,
                    gpg_trusted_armored_keys=repo_binding.gpg_trusted_armored_keys,
                    sigstore_trusted_identities=repo_binding.sigstore_trusted_identities_json,
                )
                dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))

                if not sig_res.verified:
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        output_json={
                            "decision": "reject",
                            "error_code": sig_res.error_code,
                            "reason": sig_res.error_detail,
                        },
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "commit_signature",
                        "error_code": sig_res.error_code,
                        "reason": sig_res.error_detail,
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail=f"Commit signature verification failed: {sig_res.error_detail}",
                        extra={
                            "gate": "commit_signature",
                            "commit_sha": commit_sha,
                            "error_code": sig_res.error_code,
                        },
                    )

                att = CommitAttestation(
                    workspace_id=issue.workspace_id,
                    repo_binding_id=repo_binding.id,
                    commit_sha=str(commit_sha),
                    sig_scheme=sig_res.sig_scheme,
                    signer_identity=sig_res.signer_identity,
                    key_fingerprint=sig_res.key_fingerprint,
                    verified=True,
                )
                session.add(att)
                await session.flush()

                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="allowed",
                    output_json={
                        "verified": True,
                        "sig_scheme": sig_res.sig_scheme,
                        "signer_identity": sig_res.signer_identity,
                        "key_fingerprint": sig_res.key_fingerprint,
                    },
                    duration_us=dur_us,
                )
                cur_verdict = dict(execution.verdict_json or {})
                cur_verdict["commit_attestation"] = {
                    "verified": True,
                    "sig_scheme": sig_res.sig_scheme,
                    "signer_identity": sig_res.signer_identity,
                    "key_fingerprint": sig_res.key_fingerprint,
                    "commit_sha": str(commit_sha),
                }
                execution.verdict_json = cur_verdict

            elif hook.hook_kind == "slsa_provenance":
                from database.models.repo_binding import ProjectRepoBinding  # noqa: PLC0415
                from kanban.workflows.attestation_gate import (  # noqa: PLC0415
                    verify_slsa_provenance,
                )

                slsa_bundle = (
                    proof.get("slsa_provenance")
                    or proof.get("slsa_bundle")
                    or proof.get("dsse_envelope")
                )
                head_sha = proof.get("head_sha") or proof.get("commit_sha")

                if not slsa_bundle or not head_sha:
                    dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "slsa_provenance",
                        "reason": (
                            "Missing slsa_provenance bundle or head_sha in verification_proof"
                        ),
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail="Missing slsa_provenance bundle or head_sha in verification_proof",
                        extra={"gate": "slsa_provenance"},
                    )

                slsa_bindings_stmt = select(ProjectRepoBinding).where(
                    ProjectRepoBinding.project_id == issue.project_id
                )
                slsa_bindings = (await session.execute(slsa_bindings_stmt)).scalars().all()
                trusted_keys: list[str] = []
                trusted_identities: list[dict[str, Any]] = []
                for rb in slsa_bindings:
                    if rb.ssh_allowed_signers:
                        trusted_keys.append(rb.ssh_allowed_signers)
                    if rb.sigstore_trusted_identities_json:
                        trusted_identities.extend(rb.sigstore_trusted_identities_json)

                slsa_res = verify_slsa_provenance(
                    slsa_bundle,
                    str(head_sha),
                    trusted_keys=trusted_keys,
                    trusted_identities=trusted_identities,
                )
                dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))

                if not slsa_res.verified:
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        output_json={
                            "decision": "reject",
                            "error_code": slsa_res.error_code,
                            "reason": slsa_res.error_detail,
                        },
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "slsa_provenance",
                        "error_code": slsa_res.error_code,
                        "reason": slsa_res.error_detail,
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail=f"SLSA provenance verification failed: {slsa_res.error_detail}",
                        extra={"gate": "slsa_provenance", "error_code": slsa_res.error_code},
                    )

                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="allowed",
                    output_json={
                        "verified": True,
                        "builder_id": slsa_res.builder_id,
                        "build_type": slsa_res.build_type,
                        "matched_digest": slsa_res.matched_digest,
                    },
                    duration_us=dur_us,
                )
                cur_verdict = dict(execution.verdict_json or {})
                cur_verdict["slsa_provenance"] = {
                    "verified": True,
                    "builder_id": slsa_res.builder_id,
                    "build_type": slsa_res.build_type,
                    "matched_digest": slsa_res.matched_digest,
                }
                execution.verdict_json = cur_verdict

            elif hook.hook_kind == "ci_check_run":
                from database.models.repo_binding import ProjectRepoBinding  # noqa: PLC0415
                from database.models.workspace_settings import WorkspaceSettings  # noqa: PLC0415
                from kanban.workflows.attestation_gate import (  # noqa: PLC0415
                    verify_live_ci_check_run,
                )

                ci_run_url = proof.get("ci_run_url")
                head_sha = proof.get("head_sha") or proof.get("commit_sha")

                if not ci_run_url or not head_sha:
                    dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "ci_check_run",
                        "reason": "Missing ci_run_url or head_sha for ci_check_run gate",
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail="Missing ci_run_url or head_sha for ci_check_run gate",
                        extra={"gate": "ci_check_run"},
                    )

                repo_urls_stmt = select(ProjectRepoBinding.remote_url).where(
                    ProjectRepoBinding.project_id == issue.project_id
                )
                allowed_repo_urls = [
                    str(u) for u in (await session.execute(repo_urls_stmt)).scalars().all() if u
                ]
                if not allowed_repo_urls:
                    dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        output_json={
                            "decision": "reject",
                            "error_code": "CI_REPO_BINDING_MISMATCH",
                            "reason": "Missing ProjectRepoBinding for ci_check_run gate",
                        },
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "ci_check_run",
                        "error_code": "CI_REPO_BINDING_MISMATCH",
                        "reason": "Missing ProjectRepoBinding for ci_check_run gate",
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail="Missing ProjectRepoBinding for ci_check_run gate",
                        extra={"gate": "ci_check_run", "error_code": "CI_REPO_BINDING_MISMATCH"},
                    )

                ws_air_gap = bool(
                    (
                        await session.execute(
                            select(WorkspaceSettings.air_gap_mode).where(
                                WorkspaceSettings.workspace_id == issue.workspace_id
                            )
                        )
                    ).scalar_one_or_none()
                )
                effective_air_gap = (
                    self.air_gap_mode or resolve_air_gap_mode(get_settings()) or ws_air_gap
                )

                try:
                    ci_res = await verify_live_ci_check_run(
                        str(ci_run_url),
                        str(head_sha),
                        air_gap_mode=effective_air_gap,
                        allowed_repo_urls=allowed_repo_urls,
                    )
                except ProblemException as exc:
                    dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code=exc.code,
                        output_json={
                            "decision": "reject",
                            "error_code": exc.code,
                            "reason": exc.detail,
                        },
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "ci_check_run",
                        "error_code": exc.code,
                        "reason": exc.detail,
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise
                dur_us = max(1, int((time.perf_counter() - t0) * 1_000_000))

                if not ci_res.verified:
                    await self._record_invocation(
                        session=session,
                        workspace_id=issue.workspace_id,
                        execution_id=execution.id,
                        hook=hook,
                        status="rejected",
                        error_code="PROVENANCE_ATTESTATION_FAILED",
                        output_json={
                            "decision": "reject",
                            "error_code": ci_res.error_code,
                            "reason": ci_res.error_detail,
                        },
                        duration_us=dur_us,
                    )
                    execution.status = "rejected"
                    execution.verdict_json = {
                        "decision": "reject",
                        "gate": "ci_check_run",
                        "error_code": ci_res.error_code,
                        "reason": ci_res.error_detail,
                    }
                    execution.completed_at = dt.datetime.now(dt.UTC)
                    await session.flush()
                    raise ProblemException(
                        code="PROVENANCE_ATTESTATION_FAILED",
                        status=409,
                        title="Provenance Attestation Failed",
                        detail=f"Live CI check run failed: {ci_res.error_detail}",
                        extra={"gate": "ci_check_run", "error_code": ci_res.error_code},
                    )

                await self._record_invocation(
                    session=session,
                    workspace_id=issue.workspace_id,
                    execution_id=execution.id,
                    hook=hook,
                    status="allowed",
                    output_json={
                        "verified": True,
                        "provider": ci_res.provider,
                        "run_id": ci_res.run_id,
                        "conclusion": ci_res.conclusion,
                    },
                    duration_us=dur_us,
                )
                cur_verdict = dict(execution.verdict_json or {})
                cur_verdict["ci_check_run"] = {
                    "verified": True,
                    "provider": ci_res.provider,
                    "run_id": ci_res.run_id,
                    "conclusion": ci_res.conclusion,
                }
                execution.verdict_json = cur_verdict
