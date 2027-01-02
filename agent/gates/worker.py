# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Asynchronous workflow gate worker executing AI transition gates (S14.3)."""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import time
from typing import TYPE_CHECKING, Any, Final, Protocol, get_args, runtime_checkable

from agent.context.transition_context import (
    RenderedContext,
    RepoContext,
    build_transition_context,
)
from agent.context.verdict import (
    MAX_REASON_CHARS,
    TransitionVerdict,
    VerdictGrade,
    VerdictParseError,
    VerdictResult,
    canonical_verdict_sha256,
    parse_verdict_output,
)
from agent.providers.errors import ProviderTimeout
from kanban.security.scrubber import scrub_text
from kanban.workflows.gate_types import GateDecision, resolve_effective_gate_timeout_ms

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

__all__ = [
    "GateCoordinatorProtocol",
    "GateWorker",
    "Harness",
    "HarnessRegistry",
]

_PRESERVED_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "TOOL_NOT_PERMITTED",
        "MCP_CALL_CAP_EXCEEDED",
        "TOOL_LOOP_LIMIT_EXCEEDED",
        "MODEL_INELIGIBLE_FOR_TASK",
        "EGRESS_DENIED",
        "REDIRECT_REFUSED",
        "DELEGATION_ATTENUATION_VIOLATION",
        "DELEGATION_CHAIN_REVOKED",
        "VERDICT_NON_SUBSTANTIVE_REASON",
    }
)
_RC_AGENT_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "reality-checker",
        "agency-reality-checker",
        "agency-reality-checker-done-gate",
    }
)
PASSING_PROOF_GRADES: Final[frozenset[str]] = frozenset({"A+", "A", "A-"})
_VALID_VERDICT_GRADES: Final[frozenset[str]] = frozenset(get_args(VerdictGrade))
_MAX_VERDICT_LABELS: Final[int] = 10


def _is_reality_checker_agent(agent_def: object) -> bool:
    """Return True when agent_def represents a Reality-Checker gate agent."""
    raw_slug = (
        agent_def.get("slug") if isinstance(agent_def, dict) else getattr(agent_def, "slug", None)
    )
    slug_norm = str(raw_slug or "").strip().lower()
    is_rc_flag = (
        agent_def.get("reality_checker", False)
        if isinstance(agent_def, dict)
        else getattr(agent_def, "reality_checker", False)
    )
    return bool(is_rc_flag or slug_norm in _RC_AGENT_SLUGS)


def _enforce_rc_passing_grade(result: VerdictResult, *, agent_def: object) -> GateDecision:
    """Defense-in-depth: downgrade Reality-Checker approve without A+/A/A- grade to reject."""
    decision = result.decision
    if not _is_reality_checker_agent(agent_def):
        return decision
    verdict = getattr(result, "verdict", None)
    eff_decision = verdict.decision if verdict is not None else decision.decision
    eff_grade = verdict.grade if verdict is not None else decision.grade
    if eff_decision != "approve" or (
        isinstance(eff_grade, str) and eff_grade in PASSING_PROOF_GRADES
    ):
        return decision

    coerced_grade: VerdictGrade = (
        eff_grade  # type: ignore[assignment]
        if isinstance(eff_grade, str) and eff_grade in _VALID_VERDICT_GRADES
        else "F"
    )
    labels_list = list(decision.add_labels)
    if "qa-needs-work" not in labels_list:
        if len(labels_list) < _MAX_VERDICT_LABELS:
            labels_list.append("qa-needs-work")
        else:
            labels_list[-1] = "qa-needs-work"
    grade_label = eff_grade if eff_grade is not None else "missing/None"
    downgrade_note = (
        f"\n\n[Gate policy: grade {grade_label} is below passing threshold A-; "
        "downgraded approve -> reject]"
    )
    max_base = max(0, MAX_REASON_CHARS - len(downgrade_note))
    coerced_reason = decision.reason_markdown[:max_base] + downgrade_note

    sha_bytes = decision.verdict_sha256
    if isinstance(verdict, TransitionVerdict):
        coerced_verdict = verdict.model_copy(
            update={
                "decision": "reject",
                "grade": coerced_grade,
                "reason_markdown": coerced_reason,
                "field_updates": {},
                "add_labels": labels_list,
                "add_links": [],
            }
        )
        sha_bytes, _ = canonical_verdict_sha256(coerced_verdict)

    return dataclasses.replace(
        decision,
        decision="reject",
        reason_markdown=coerced_reason,
        field_updates={},
        add_labels=tuple(labels_list),
        add_links=(),
        grade=coerced_grade,
        verdict_sha256=sha_bytes,
    )


@runtime_checkable
class Harness(Protocol):
    """Protocol for execution harnesses running transition gates."""

    async def run(self, ctx: RenderedContext, agent_def: object) -> bytes:
        """Execute agent invocation and return raw stdout bytes."""
        ...


@runtime_checkable
class GateCoordinatorProtocol(Protocol):
    """Protocol for workflow gate coordinator recording verdicts and failures."""

    def record_decision(
        self, execution_id: object, hook_id: object, decision: object
    ) -> Awaitable[object] | object:
        """Record a validated gate decision."""
        ...

    def record_failure(
        self, execution_id: object, hook_id: object, code: str
    ) -> Awaitable[object] | object:
        """Record a gate failure or timeout."""
        ...


def _accepts_detail(func: Callable[..., object]) -> bool:
    """Return True if the callable accepts a ``detail`` keyword argument."""
    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False
    return "detail" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _attach_verification_proof(
    agent_def: object,
    execution: object,
    issue: object,
    payload: dict[str, Any],
) -> object:
    """Forward verification_proof onto dict agent_def when carried by execution/issue/payload."""
    if not isinstance(agent_def, dict) or "verification_proof" in agent_def:
        return agent_def
    for source in (execution, issue, payload):
        vp = (
            source.get("verification_proof")
            if isinstance(source, dict)
            else getattr(source, "verification_proof", None)
        )
        if isinstance(vp, dict):
            return {**agent_def, "verification_proof": vp}
    return agent_def


def _with_effective_latency(decision: GateDecision, ctx: object, fallback_ms: int) -> GateDecision:
    """Populate non-zero latency_ms on GateDecision dataclasses when unset."""
    if decision.latency_ms <= 0:
        tc_dur = getattr(getattr(ctx, "transcript_collector", None), "duration_ms", None)
        eff_lat = tc_dur if isinstance(tc_dur, int) and tc_dur > 0 else fallback_ms
        return dataclasses.replace(decision, latency_ms=eff_lat)
    return decision


class HarnessRegistry:
    """Registry of pluggable execution harnesses keyed by harness_kind."""

    def __init__(
        self,
        *,
        auto_register_defaults: bool = True,
        register_defaults: bool | None = None,
    ) -> None:
        """Initialize harness registry."""
        self._harnesses: dict[str, Harness] = {}
        should_register = (
            register_defaults if register_defaults is not None else auto_register_defaults
        )
        if should_register:
            self._register_defaults()

    def _register_defaults(self) -> None:
        try:
            from agent.harnesses.in_app_sdk import InAppSdkHarness  # noqa: PLC0415

            self._harnesses["in_app_sdk"] = InAppSdkHarness()
        except ImportError:
            pass
        try:
            from agent.runners.cli_pipe import CliPipeHarness  # noqa: PLC0415

            self._harnesses["cli_pipe"] = CliPipeHarness()
        except ImportError:
            pass
        try:
            from agent.harnesses.remote_runner import RemoteRunnerHarness  # noqa: PLC0415

            self._harnesses["remote_runner"] = RemoteRunnerHarness()
        except ImportError:
            pass

    def register(self, harness_kind: str, harness: Harness) -> None:
        """Register an execution harness implementation."""
        self._harnesses[harness_kind] = harness

    def get(self, harness_kind: str) -> Harness | None:
        """Retrieve a registered harness by kind name."""
        return self._harnesses.get(harness_kind)

    def __contains__(self, harness_kind: str) -> bool:
        """Check if harness kind is registered."""
        return harness_kind in self._harnesses


class GateWorker:
    """Consumes workflow.gate.dispatch outbox events and executes gate interceptors."""

    def __init__(
        self,
        registry: HarnessRegistry,
        coordinator: object = None,
        *,
        entity_loader: (
            Callable[[object], Awaitable[tuple[object, object, object, object, object]]] | None
        ) = None,
    ) -> None:
        """Initialize GateWorker with harness registry and coordinator."""
        self._registry = registry
        self._coordinator = coordinator
        self._entity_loader = entity_loader

    async def _record_failure(
        self,
        execution_id: str,
        hook_id: str,
        code: str,
        exc: BaseException | None = None,
        *,
        legacy_append: bool = True,
    ) -> None:
        """Record a failure with a bounded code and scrubbed detail (3-arg mocks supported)."""
        if self._coordinator is None:
            return
        func = getattr(self._coordinator, "record_failure", None)
        if func is None:
            return
        detail = scrub_text(str(exc))[:16384] if exc is not None and str(exc) else None
        accepts_detail = False
        if detail is None or (not legacy_append and not _accepts_detail(func)):
            res = func(
                execution_id,
                hook_id,
                code,
                **({"detail": detail} if detail and _accepts_detail(func) else {}),
            )
            if inspect.isawaitable(res):
                await res
            return
        try:
            params = inspect.signature(func).parameters
            accepts_detail = "detail" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
        except (TypeError, ValueError):
            accepts_detail = False
        if accepts_detail:
            res = func(execution_id, hook_id, code, detail=detail)
        else:
            res = func(execution_id, hook_id, f"{code}: {detail}" if detail else code)
        if inspect.isawaitable(res):
            await res

    async def _invoke_coordinator(self, method_name: str, *args: object) -> None:
        """Safely invoke synchronous or asynchronous coordinator methods."""
        if self._coordinator is None:
            return
        func = getattr(self._coordinator, method_name, None)
        if func is None:
            return

        res = func(*args)
        if inspect.isawaitable(res):
            await res

    async def _resolve_entities(
        self, event: object
    ) -> tuple[object, object, object, RepoContext | None, object]:
        """Extract or load execution, issue, agent_def, repo_context, and mcp_urls."""
        if self._entity_loader is not None:
            res = await self._entity_loader(event)
            ex, iss, ag, rc, mcp = res
            return ex, iss, ag, rc if isinstance(rc, RepoContext) else None, mcp

        # Direct extraction from event attributes or dictionary payload
        payload: dict[str, Any] = (
            event
            if isinstance(event, dict)
            else (
                getattr(event, "payload", {})
                if isinstance(getattr(event, "payload", None), dict)
                else {}
            )
        )
        execution = (
            getattr(event, "execution", None)
            or payload.get("execution")
            or {
                "id": payload.get("execution_id", "0196ed40-7b2a-7000-8000-112233445566"),
                "project_key": payload.get("project_key", "KAN"),
                "from_state": payload.get("from_state", "In Review"),
                "to_state": payload.get("to_state", "Done"),
                "actor": payload.get("actor", "@system"),
                "allowed_mutable_fields": payload.get(
                    "allowed_mutable_fields", ("labels", "priority")
                ),
            }
        )
        issue = (
            getattr(event, "issue", None)
            or payload.get("issue")
            or {
                "key": payload.get("issue_key", "KAN-142"),
                "summary": payload.get("summary", ""),
                "description_markdown": payload.get("description_markdown", ""),
            }
        )
        agent_def = (
            getattr(event, "agent_def", None)
            or payload.get("agent_def")
            or {
                "slug": payload.get("agent_slug", "forensic-code-check"),
                "harness_kind": payload.get("harness_kind", "cli_pipe"),
                "timeout_ms": payload.get("timeout_ms", 60_000),
                "repo_access_mode": payload.get("repo_access_mode", "read-only"),
            }
        )
        raw_repo_context = getattr(event, "repo_context", None) or payload.get("repo_context")
        repo_context = raw_repo_context if isinstance(raw_repo_context, RepoContext) else None
        mcp_urls = getattr(event, "mcp_urls", None) or payload.get("mcp_urls")
        return execution, issue, agent_def, repo_context, mcp_urls

    async def _persist_ctx_transcript(  # noqa: PLR0913
        self,
        execution_id: Any,  # noqa: ANN401
        hook_id: Any,  # noqa: ANN401
        ctx: Any,  # noqa: ANN401
        outcome_status: str,
        *,
        is_partial: bool,
        error_code: str | None = None,
        force_outcome: bool = False,
    ) -> None:
        tc = getattr(ctx, "transcript_collector", None)
        if tc is None:
            return
        if force_outcome or tc.outcome_status == "running":
            tc.set_outcome(outcome_status, is_partial=is_partial, error_code=error_code)
        await self._invoke_coordinator(
            "record_transcript",
            execution_id,
            hook_id,
            tc.to_persisted_fields(
                ephemeral_token=getattr(ctx, "ephemeral_token", None),
                verdict_nonce=getattr(ctx, "verdict_nonce", None),
            ),
        )

    async def handle_dispatch(self, event: object) -> None:  # noqa: C901, PLR0912, PLR0915
        """Handle a single workflow.gate.dispatch event."""
        payload: dict[str, Any] = (
            event
            if isinstance(event, dict)
            else (
                getattr(event, "payload", {})
                if isinstance(getattr(event, "payload", None), dict)
                else {}
            )
        )
        execution_id = str(payload.get("execution_id") or getattr(event, "execution_id", ""))
        hook_id = str(payload.get("hook_id") or getattr(event, "hook_id", ""))

        try:
            execution, issue, agent_def, repo_ctx, mcp_urls = await self._resolve_entities(event)
        except Exception as exc:  # noqa: BLE001
            await self._record_failure(execution_id, hook_id, "ENTITY_LOAD_FAILED", exc)
            return

        if not execution_id and execution:
            execution_id = str(
                getattr(execution, "id", None)
                or (execution.get("id") if isinstance(execution, dict) else "")
                or ""
            )

        harness_kind = (
            getattr(agent_def, "harness_kind", None)
            or (agent_def.get("harness_kind") if isinstance(agent_def, dict) else None)
            or payload.get("harness_kind")
            or "in_app_sdk"
        )
        harness = self._registry.get(str(harness_kind))
        if harness is None:
            await self._record_failure(execution_id, hook_id, "HARNESS_UNAVAILABLE")
            return

        event_dict: dict[str, Any] = event if isinstance(event, dict) else {}
        raw_timeout = (
            event_dict.get("timeout_ms")
            or payload.get("timeout_ms")
            or getattr(event, "timeout_ms", None)
            or getattr(agent_def, "timeout_ms", None)
            or (agent_def.get("timeout_ms") if isinstance(agent_def, dict) else None)
            or 60_000
        )
        if isinstance(raw_timeout, bool):
            timeout_ms = resolve_effective_gate_timeout_ms(
                hook_timeout_ms=None, project_default_timeout_ms=None, agent_timeout_ms=None
            )
        else:
            try:
                timeout_ms = resolve_effective_gate_timeout_ms(
                    hook_timeout_ms=int(raw_timeout),
                    project_default_timeout_ms=None,
                    agent_timeout_ms=None,
                )
            except (TypeError, ValueError):
                timeout_ms = resolve_effective_gate_timeout_ms(
                    hook_timeout_ms=None, project_default_timeout_ms=None, agent_timeout_ms=None
                )

        effective_agent_def = _attach_verification_proof(agent_def, execution, issue, payload)

        ctx: RenderedContext | None = None
        try:
            try:
                ctx = build_transition_context(execution, issue, agent_def, repo_ctx, mcp_urls)
            except Exception as exc:  # noqa: BLE001
                await self._record_failure(execution_id, hook_id, "CONTEXT_BUILD_FAILED", exc)
                return

            from agent.gates.runner import (  # noqa: PLC0415
                GateAttenuationViolationError,
                attest_gate_dispatch_attenuation,
            )

            try:
                attest_gate_dispatch_attenuation(
                    ctx=ctx,
                    execution=execution,
                    issue=issue,
                    agent_def=effective_agent_def,
                    payload=payload,
                    execution_id=execution_id,
                    hook_id=hook_id,
                    timeout_ms=timeout_ms,
                )
            except GateAttenuationViolationError as exc:
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    "error",
                    is_partial=True,
                    error_code=exc.code,
                    force_outcome=True,
                )
                await self._record_failure(execution_id, hook_id, exc.code, exc)
                return

            t_run_start = time.perf_counter()
            try:
                async with asyncio.timeout(float(timeout_ms) / 1000.0):
                    raw_output = await harness.run(ctx, effective_agent_def)
            except asyncio.CancelledError:
                await asyncio.shield(
                    self._persist_ctx_transcript(
                        execution_id,
                        hook_id,
                        ctx,
                        "timed_out",
                        is_partial=True,
                        error_code="GATE_TIMEOUT",
                        force_outcome=True,
                    )
                )
                raise
            except (TimeoutError, ProviderTimeout):
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    "timed_out",
                    is_partial=True,
                    error_code="GATE_TIMEOUT",
                    force_outcome=True,
                )
                await self._record_failure(execution_id, hook_id, "GATE_TIMEOUT")
                return
            except Exception as exc:  # noqa: BLE001
                raw_err_code = getattr(exc, "code", None)
                clean_code = (
                    str(raw_err_code).strip()
                    if isinstance(raw_err_code, str) and raw_err_code.strip()
                    else "HARNESS_ERROR"
                )
                failure_code = (
                    clean_code if clean_code in _PRESERVED_FAILURE_CODES else "HARNESS_ERROR"
                )
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    "error",
                    is_partial=True,
                    error_code=clean_code,
                    force_outcome=True,
                )
                await self._record_failure(execution_id, hook_id, failure_code, exc)
                return

            elapsed_run_ms = max(1, round((time.perf_counter() - t_run_start) * 1000.0))
            try:
                result = parse_verdict_output(raw_output, ctx)
                enforced_decision = _enforce_rc_passing_grade(result, agent_def=agent_def)
                decision = _with_effective_latency(enforced_decision, ctx, elapsed_run_ms)
                outcome_label = (
                    "approved" if getattr(decision, "decision", None) == "approve" else "rejected"
                )
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    outcome_label,
                    is_partial=False,
                    force_outcome=True,
                )
                await self._invoke_coordinator("record_decision", execution_id, hook_id, decision)
            except VerdictParseError as exc:
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    "error",
                    is_partial=True,
                    error_code=exc.code,
                    force_outcome=True,
                )
                await self._record_failure(
                    execution_id, hook_id, exc.code, exc, legacy_append=False
                )
            except Exception as exc:  # noqa: BLE001
                await self._persist_ctx_transcript(
                    execution_id,
                    hook_id,
                    ctx,
                    "error",
                    is_partial=True,
                    error_code="VERDICT_MALFORMED",
                    force_outcome=True,
                )
                await self._record_failure(execution_id, hook_id, "VERDICT_MALFORMED", exc)
        finally:
            if ctx is not None:
                ctx.destroy()
