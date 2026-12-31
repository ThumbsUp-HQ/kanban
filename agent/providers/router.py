# Copyright 2026 Kanban Platform Contributors
"""Resilient provider router with circuit breaking and air-gap enforcement."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from uuid import UUID

from agent.providers.air_gap import AirGapGuard
from agent.providers.base import (
    CompletionRequest,
    EmbedBatchRequest,
    HealthStatus,
    LLMProvider,
    StreamChunk,
    StructuredRequest,
    StructuredResponse,
    ToolCallRequest,
    ToolProbeResult,
    ToolProbingProvider,
)
from agent.providers.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerState,
    is_availability_failure,
)
from agent.providers.errors import (
    AllProvidersUnavailable,
    EgressDenied,
    ProviderPolicyError,
    ProviderTimeout,
)
from kanban.ai_config.net_guard import EgressDeniedError, enforce_local_private_egress

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence

    from pydantic import BaseModel

__all__ = [
    "MAX_FAILOVER_CANDIDATES",
    "ProviderRouter",
    "RouteCandidate",
]

_logger = logging.getLogger(__name__)

MAX_FAILOVER_CANDIDATES: int = 8


@lru_cache(maxsize=1)
def _concrete_provider_types() -> tuple[tuple[type[Any], str], ...]:
    """Return concrete real provider classes mapped to canonical kinds."""
    from agent.providers.gemini import GeminiProvider  # noqa: PLC0415
    from agent.providers.ollama import OllamaProvider  # noqa: PLC0415
    from agent.providers.openai_provider import OpenAIProvider  # noqa: PLC0415

    return (
        (GeminiProvider, "gemini"),
        (OpenAIProvider, "openai"),
        (OllamaProvider, "ollama"),
    )


@lru_cache(maxsize=1)
def _fixture_provider_type() -> type[Any]:
    """Return exact FixtureLLMProvider class without matching custom test subclasses."""
    from agent.testing.fixtures import FixtureLLMProvider  # noqa: PLC0415

    return FixtureLLMProvider


@dataclass(frozen=True)
class RouteCandidate:
    """Candidate LLMProvider registered with the provider router."""

    provider_config_id: UUID
    provider: LLMProvider
    residency_tier: str
    priority: int


class ProviderRouter:
    """Multi-candidate router with residency locking, circuit breaking and air-gap guard."""

    def __init__(  # noqa: PLR0913
        self,
        workspace_id: UUID | str,
        candidates: Sequence[RouteCandidate],
        *,
        air_gap_mode: bool | None = None,
        required_residency_tier: str | None = None,
        breakers: CircuitBreaker | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize provider router for a specific workspace and candidate set."""
        self.workspace_id: UUID = UUID(str(workspace_id))
        self._candidates: list[RouteCandidate] = list(candidates)
        self.air_gap_mode: bool | None = air_gap_mode
        self.required_residency_tier: str | None = required_residency_tier
        self._clock: Callable[[], float] = clock
        self._breakers: CircuitBreaker = (
            breakers if breakers is not None else CircuitBreaker(clock=clock)
        )
        self.last_route_trace: list[dict[str, Any]] = []

    @property
    def residency_tier(self) -> str:
        """Return residency tier of the primary candidate."""
        if self._candidates:
            sorted_candidates = sorted(self._candidates, key=lambda c: c.priority)
            return sorted_candidates[0].residency_tier
        return "router"

    def _record_trace(
        self,
        candidate_id: UUID,
        outcome: str,
        state: str,
        ttft_ms: float | None = None,
    ) -> None:
        self.last_route_trace.append(
            {
                "provider_config_id": str(candidate_id),
                "outcome": outcome,
                "breaker_state": state,
                "ttft_ms": ttft_ms,
            }
        )

    def _is_candidate_available(self, candidate_id: UUID) -> bool:
        st = self._breakers.get_state(self.workspace_id, candidate_id)
        if st == CircuitBreakerState.OPEN:
            self._record_trace(candidate_id, "skipped_breaker_open", st.value)
            return False
        if not self._breakers.can_attempt(self.workspace_id, candidate_id):
            self._record_trace(candidate_id, "skipped_probe_in_flight", st.value)
            return False
        return True

    def _get_candidate_kind(self, candidate: RouteCandidate) -> str:
        """Determine candidate kind strictly from provider identity, never residency_tier."""
        provider = candidate.provider
        resolved: str | None = None
        for cls, canonical in _concrete_provider_types():
            if isinstance(provider, cls):
                resolved = canonical
                break
        if resolved is None and type(provider) is _fixture_provider_type():
            resolved = "fixture"
        if resolved is None:
            kind = getattr(provider, "kind", None)
            if isinstance(kind, str) and kind.strip():
                resolved = kind.strip().lower()
        if resolved is None:
            c_name = type(provider).__name__.lower()
            for token in ("gemini", "openai", "ollama", "fixture"):
                if token in c_name:
                    resolved = token
                    break
        return resolved or "unknown"

    async def _enforce_air_gap_egress(self, candidate: RouteCandidate) -> None:
        """Enforce air-gap policy and async DNS/CIDR verification on private CIDRs."""
        kind = self._get_candidate_kind(candidate)
        settings = getattr(candidate.provider, "_settings", None) or getattr(
            candidate.provider, "settings", None
        )
        AirGapGuard.check(kind, settings=settings, air_gap_mode=self.air_gap_mode)
        if kind == "fixture":
            return

        raw_url = getattr(settings, "base_url", None) if settings is not None else None
        if raw_url is None:
            raw_url = getattr(candidate.provider, "base_url", None) or getattr(
                candidate.provider, "_raw_base_url", None
            )
        if raw_url is not None:
            resolver = getattr(candidate.provider, "_resolver", None)
            try:
                await enforce_local_private_egress(str(raw_url), resolver=resolver)
            except EgressDeniedError as err:
                raise EgressDenied(str(err), code=err.code) from err

    def _select_eligible_from_candidates(
        self,
        candidates: Sequence[RouteCandidate],
        *,
        required_residency_tier: str | None = None,
    ) -> list[RouteCandidate]:
        if not candidates:
            msg = "No provider available in residency tier"
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

        sorted_candidates = sorted(candidates, key=lambda c: c.priority)

        first_candidate: RouteCandidate | None = None
        for c in sorted_candidates:
            st = self._breakers.get_state(self.workspace_id, c.provider_config_id)
            if st != CircuitBreakerState.OPEN:
                first_candidate = c
                break

        if first_candidate is None:
            msg = "All candidate providers unavailable (circuit breakers OPEN)"
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

        target_tier = required_residency_tier or self.required_residency_tier
        if target_tier is not None:
            eligible = [c for c in sorted_candidates if c.residency_tier == target_tier]
        else:
            # Always lock failover strictly to primary candidate residency tier regardless
            # of air_gap_mode so cross-residency cloud failover can never occur.
            target_residency = first_candidate.residency_tier
            eligible = [c for c in sorted_candidates if c.residency_tier == target_residency]

        if not eligible:
            msg = "No provider available in residency tier"
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

        return eligible[:MAX_FAILOVER_CANDIDATES]

    def _get_eligible_candidates(
        self,
        *,
        required_residency_tier: str | None = None,
    ) -> list[RouteCandidate]:
        candidates = self._candidates

        if self.air_gap_mode is not False:
            allowed: list[RouteCandidate] = []
            for c in candidates:
                kind = self._get_candidate_kind(c)
                settings = getattr(c.provider, "_settings", None)
                try:
                    AirGapGuard.check(kind, settings=settings, air_gap_mode=self.air_gap_mode)
                    allowed.append(c)
                except EgressDenied:
                    pass
            candidates = allowed

        return self._select_eligible_from_candidates(
            candidates,
            required_residency_tier=required_residency_tier,
        )

    async def _get_air_gap_eligible_candidates(
        self,
        *,
        required_residency_tier: str | None = None,
    ) -> list[RouteCandidate]:
        candidates = self._candidates

        if self.air_gap_mode is not False:
            allowed: list[RouteCandidate] = []
            for c in candidates:
                try:
                    await self._enforce_air_gap_egress(c)
                    allowed.append(c)
                except EgressDenied as err:
                    _logger.warning(
                        "Air-gap egress guard blocked candidate %s: %s",
                        c.provider_config_id,
                        err,
                    )
            candidates = allowed

        return self._select_eligible_from_candidates(
            candidates,
            required_residency_tier=required_residency_tier,
        )

    @staticmethod
    async def _close_stream_iter(stream_iter: AsyncIterator[StreamChunk]) -> None:
        if hasattr(stream_iter, "aclose"):
            await stream_iter.aclose()

    async def _try_get_first_chunk(
        self,
        stream_iter: AsyncIterator[StreamChunk],
        ttft_deadline_ms: int | None,
    ) -> StreamChunk:
        if ttft_deadline_ms is not None:
            timeout_s = ttft_deadline_ms / 1000.0
            try:
                async with asyncio.timeout(timeout_s):
                    return await anext(stream_iter)
            except TimeoutError as err:
                await self._close_stream_iter(stream_iter)
                msg = f"TTFT SLA breached ({ttft_deadline_ms}ms)"
                raise ProviderTimeout(msg, code="TIMEOUT") from err
        return await anext(stream_iter)

    @classmethod
    async def _stream_tail(
        cls,
        stream_iter: AsyncIterator[StreamChunk],
    ) -> AsyncIterator[StreamChunk]:
        try:
            async for chunk in stream_iter:
                yield chunk
        except BaseException:
            await cls._close_stream_iter(stream_iter)
            raise

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """Stream token chunks across eligible candidates with failover before first chunk."""
        self.last_route_trace = []
        eligible = await self._get_air_gap_eligible_candidates()
        last_err: BaseException | None = None

        for candidate in eligible:
            cid = candidate.provider_config_id
            with self._breakers.probe_slot(self.workspace_id, cid) as allowed:
                if not allowed:
                    continue

                stream_iter = candidate.provider.stream_complete(req)
                first_chunk, empty_stream, err = await self._probe_stream_first_chunk(
                    cid, stream_iter, req.ttft_deadline_ms
                )
            if empty_stream:
                return
            if err is not None:
                last_err = err
                continue
            if first_chunk is not None:
                self._breakers.record_success(self.workspace_id, cid)
                st = self._breakers.get_state(self.workspace_id, cid)
                self._record_trace(cid, "success", st.value, first_chunk.ttft_ms)
                yield first_chunk
                async for chunk in self._stream_tail(stream_iter):
                    yield chunk
                return

        msg = "All candidate providers failed in residency tier"
        if last_err is not None:
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER") from last_err
        raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

    async def _probe_stream_first_chunk(
        self,
        cid: UUID,
        stream_iter: AsyncIterator[StreamChunk],
        ttft_deadline_ms: int | None,
    ) -> tuple[StreamChunk | None, bool, BaseException | None]:
        try:
            first_chunk = await self._try_get_first_chunk(stream_iter, ttft_deadline_ms)
        except StopAsyncIteration:
            self._breakers.record_success(self.workspace_id, cid)
            st = self._breakers.get_state(self.workspace_id, cid)
            self._record_trace(cid, "success", st.value)
            return None, True, None
        except Exception as err:
            st = self._breakers.get_state(self.workspace_id, cid)
            if not is_availability_failure(err):
                self._record_trace(cid, "policy_or_content_error", st.value)
                await self._close_stream_iter(stream_iter)
                raise
            self._breakers.record_failure(self.workspace_id, cid, err)
            new_st = self._breakers.get_state(self.workspace_id, cid)
            self._record_trace(cid, "failure", new_st.value)
            await self._close_stream_iter(stream_iter)
            return None, False, err
        except BaseException:
            await self._close_stream_iter(stream_iter)
            raise
        return first_chunk, False, None

    async def generate_structured[TModel: BaseModel](
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        """Generate structured output with same-residency failover and TTFT timeout."""
        self.last_route_trace = []
        eligible = await self._get_air_gap_eligible_candidates()
        last_err: BaseException | None = None

        for candidate in eligible:
            cid = candidate.provider_config_id
            with self._breakers.probe_slot(self.workspace_id, cid) as allowed:
                if not allowed:
                    continue

                try:
                    if req.ttft_deadline_ms is not None:
                        timeout_s = req.ttft_deadline_ms / 1000.0
                        try:
                            async with asyncio.timeout(timeout_s):
                                resp = await candidate.provider.generate_structured(req)
                        except TimeoutError as err:
                            msg = f"TTFT SLA breached ({req.ttft_deadline_ms}ms)"
                            raise ProviderTimeout(msg, code="TIMEOUT") from err
                    else:
                        resp = await candidate.provider.generate_structured(req)
                except Exception as err:
                    last_err = err
                    st = self._breakers.get_state(self.workspace_id, cid)
                    if not is_availability_failure(err):
                        self._record_trace(cid, "policy_or_content_error", st.value)
                        raise
                    self._breakers.record_failure(self.workspace_id, cid, err)
                    new_st = self._breakers.get_state(self.workspace_id, cid)
                    self._record_trace(cid, "failure", new_st.value)
                    continue

                self._breakers.record_success(self.workspace_id, cid)
                st = self._breakers.get_state(self.workspace_id, cid)
                self._record_trace(cid, "success", st.value, resp.ttft_ms)
                return resp

        msg = "All candidate providers failed in residency tier"
        if last_err is not None:
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER") from last_err
        raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

    async def probe_tool_call(self, req: ToolCallRequest) -> ToolProbeResult:
        """Probe single-turn streaming tool calling with same-residency failover."""
        self.last_route_trace = []
        eligible = await self._get_air_gap_eligible_candidates()
        last_err: BaseException | None = None
        saw_probing_candidate = False

        for candidate in eligible:
            cid = candidate.provider_config_id
            with self._breakers.probe_slot(self.workspace_id, cid) as allowed:
                if not allowed:
                    continue
                if not isinstance(candidate.provider, ToolProbingProvider):
                    st = self._breakers.get_state(self.workspace_id, cid)
                    self._record_trace(cid, "skipped_unsupported", st.value)
                    continue

                saw_probing_candidate = True
                try:
                    if req.ttft_deadline_ms is not None:
                        timeout_s = req.ttft_deadline_ms / 1000.0
                        try:
                            async with asyncio.timeout(timeout_s):
                                resp = await candidate.provider.probe_tool_call(req)
                        except TimeoutError as err:
                            msg = f"TTFT SLA breached ({req.ttft_deadline_ms}ms)"
                            raise ProviderTimeout(msg, code="TIMEOUT") from err
                    else:
                        resp = await candidate.provider.probe_tool_call(req)
                except Exception as err:
                    last_err = err
                    st = self._breakers.get_state(self.workspace_id, cid)
                    if not is_availability_failure(err):
                        self._record_trace(cid, "policy_or_content_error", st.value)
                        raise
                    self._breakers.record_failure(self.workspace_id, cid, err)
                    new_st = self._breakers.get_state(self.workspace_id, cid)
                    self._record_trace(cid, "failure", new_st.value)
                    continue

                self._breakers.record_success(self.workspace_id, cid)
                st = self._breakers.get_state(self.workspace_id, cid)
                self._record_trace(cid, "success", st.value, resp.ttft_ms)
                return resp

        if not saw_probing_candidate and last_err is None:
            msg = "No eligible candidate provider implements ToolProbingProvider"
            raise ProviderPolicyError(msg, code="TOOL_CALLING_UNSUPPORTED")

        msg = "All candidate providers failed in residency tier"
        if last_err is not None:
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER") from last_err
        raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

    async def embed_batch(self, req: EmbedBatchRequest) -> list[list[float]]:
        """Generate vector embeddings with same-residency failover."""
        self.last_route_trace = []
        eligible = await self._get_air_gap_eligible_candidates()
        last_err: BaseException | None = None

        for candidate in eligible:
            cid = candidate.provider_config_id
            with self._breakers.probe_slot(self.workspace_id, cid) as allowed:
                if not allowed:
                    continue

                try:
                    vectors = await candidate.provider.embed_batch(req)
                except Exception as err:
                    last_err = err
                    st = self._breakers.get_state(self.workspace_id, cid)
                    if not is_availability_failure(err):
                        self._record_trace(cid, "policy_or_content_error", st.value)
                        raise
                    self._breakers.record_failure(self.workspace_id, cid, err)
                    new_st = self._breakers.get_state(self.workspace_id, cid)
                    self._record_trace(cid, "failure", new_st.value)
                    continue

                self._breakers.record_success(self.workspace_id, cid)
                st = self._breakers.get_state(self.workspace_id, cid)
                self._record_trace(cid, "success", st.value, None)
                return vectors

        msg = "All candidate providers failed in residency tier"
        if last_err is not None:
            raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER") from last_err
        raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")

    async def health_probe(self) -> HealthStatus:
        """Probe candidate health, returning first successful response."""
        eligible = await self._get_air_gap_eligible_candidates()
        for candidate in eligible:
            cid = candidate.provider_config_id
            with self._breakers.probe_slot(self.workspace_id, cid) as allowed:
                if not allowed:
                    continue
                try:
                    status = await candidate.provider.health_probe()
                    if status.ok:
                        self._breakers.record_success(self.workspace_id, cid)
                        return status
                except Exception as err:  # noqa: BLE001
                    _logger.debug("Candidate health probe failed: %s", err)
        return HealthStatus(ok=False, latency_ms=0.0, detail="All providers unhealthy")
