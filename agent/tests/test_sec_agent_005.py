# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-719 / SEC-AGENT-005 HALF_OPEN circuit breaker wedge."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from agent.providers.base import (
    CompletionRequest,
    EmbedBatchRequest,
    HealthStatus,
    LLMProvider,
    StreamChunk,
    StructuredRequest,
    StructuredResponse,
    ToolCallRequest,
    ToolDefinition,
    ToolProbeResult,
)
from agent.providers.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerState,
)
from agent.providers.errors import (
    AllProvidersUnavailable,
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderRefusal,
    ProviderSafetyBlock,
    ProviderSchemaError,
)
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.testing.fixtures import FixtureLLMProvider, load_cassette

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable


class _FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self._now = initial

    def __call__(self) -> float:
        return self._now

    def advance(self, delta: float) -> None:
        self._now += delta


class _OkModel(BaseModel):
    ok: bool = True


class _ControllableProvider:
    kind = "ollama"

    def __init__(self) -> None:
        self.stream_mode: str = "ok"
        self.struct_mode: str = "ok"
        self.probe_mode: str = "ok"
        self.embed_mode: str = "ok"
        self.health_mode: str = "ok"
        self.aclosed_count: int = 0
        self.stream_started = asyncio.Event()
        self.struct_started = asyncio.Event()
        self.probe_started = asyncio.Event()
        self.embed_started = asyncio.Event()
        self.health_started = asyncio.Event()

    @property
    def residency_tier(self) -> str:
        return "local"

    def stream_complete(self, _req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        outer = self

        class _Gen:
            def __init__(self) -> None:
                self._step = 0

            def __aiter__(self) -> _Gen:
                return self

            async def __anext__(self) -> StreamChunk:
                if outer.stream_mode == "hang":
                    outer.stream_started.set()
                    await asyncio.sleep(10.0)
                if outer.stream_mode == "safety":
                    msg = "safety block"
                    raise ProviderSafetyBlock(msg)
                if outer.stream_mode == "hang_tail":
                    if self._step == 0:
                        self._step = 1
                        return StreamChunk(delta="first", index=0, ttft_ms=1.0)
                    outer.stream_started.set()
                    await asyncio.sleep(10.0)
                if self._step == 0:
                    self._step = 1
                    return StreamChunk(delta="ok", index=0, ttft_ms=1.0)
                raise StopAsyncIteration

            async def aclose(self) -> None:
                outer.aclosed_count += 1

        return _Gen()

    async def generate_structured[TModel: BaseModel](
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        if self.struct_mode == "hang":
            self.struct_started.set()
            await asyncio.sleep(10.0)
        if self.struct_mode == "refusal":
            msg = "model refused"
            raise ProviderRefusal(msg)
        if self.struct_mode == "schema":
            msg = "bad schema"
            raise ProviderSchemaError(msg)
        parsed = req.response_model.model_validate({"ok": True})
        return StructuredResponse(
            parsed=parsed,
            raw_json='{"ok": true}',
            ttft_ms=1.0,
            total_latency_ms=1.0,
            prompt_tokens=1,
            completion_tokens=1,
        )

    async def probe_tool_call(self, _req: ToolCallRequest) -> ToolProbeResult:
        if self.probe_mode == "hang":
            self.probe_started.set()
            await asyncio.sleep(10.0)
        if self.probe_mode == "policy":
            msg = "policy error"
            raise ProviderPolicyError(msg)
        return ToolProbeResult(tool_calls=(), ttft_ms=1.0, total_latency_ms=1.0)

    async def embed_batch(self, _req: EmbedBatchRequest) -> list[list[float]]:
        if self.embed_mode == "hang":
            self.embed_started.set()
            await asyncio.sleep(10.0)
        if self.embed_mode == "policy":
            msg = "policy error"
            raise ProviderPolicyError(msg)
        return [[0.5, 0.5]]

    async def health_probe(self) -> HealthStatus:
        if self.health_mode == "hang":
            self.health_started.set()
            await asyncio.sleep(10.0)
        if self.health_mode == "unhealthy":
            return HealthStatus(ok=False, latency_ms=2.0, detail="degraded")
        if self.health_mode == "exc":
            msg = "probe socket crash"
            raise RuntimeError(msg)
        return HealthStatus(ok=True, latency_ms=1.0, detail="ok")


class _NoToolProbe:
    kind = "ollama"

    @property
    def residency_tier(self) -> str:
        return "local"

    def stream_complete(self, _req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        msg = "unused"
        raise NotImplementedError(msg)

    async def generate_structured[TModel: BaseModel](
        self, _req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        msg = "unused"
        raise NotImplementedError(msg)

    async def embed_batch(self, _req: EmbedBatchRequest) -> list[list[float]]:
        return []

    async def health_probe(self) -> HealthStatus:
        return HealthStatus(ok=True, latency_ms=1.0, detail="ok")


def _trip_to_half_open(clock: _FakeClock) -> tuple[CircuitBreaker, UUID, UUID]:
    ws_id = uuid4()
    cid = uuid4()
    breaker = CircuitBreaker(failure_threshold=1, open_cooldown_s=10.0, clock=clock)
    breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.OPEN
    clock.advance(10.0)
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.HALF_OPEN
    return breaker, ws_id, cid


# ---------------------------------------------------------------------------
# 1. Positive Cases: Authorized HALF_OPEN Recovery & Concurrent Slot Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_005_positive_half_open_probe_and_fixture_parity() -> None:
    """Positive: HALF_OPEN admits 1 probe, closes on success, and keeps Fixture parity."""
    clock = _FakeClock()
    breaker, ws_id, cid = _trip_to_half_open(clock)
    prov = _ControllableProvider()
    router = ProviderRouter(
        ws_id, [RouteCandidate(cid, cast("LLMProvider", prov), "local", 0)], breakers=breaker
    )

    chunks = [c async for c in router.stream_complete(CompletionRequest(model="m", prompt="hi"))]
    assert [c.delta for c in chunks] == ["ok"]
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.CLOSED
    assert router._is_candidate_available(cid) is True  # noqa: SLF001

    breaker2, ws2, cid2 = _trip_to_half_open(clock)
    with breaker2.probe_slot(ws2, cid2) as first_allowed:
        assert first_allowed is True
        with breaker2.probe_slot(ws2, cid2) as second_allowed:
            assert second_allowed is False
        assert breaker2.can_attempt(ws2, cid2) is False
    assert breaker2.can_attempt(ws2, cid2) is True

    cas = load_cassette("tests/fixtures/ai/router_primary_ok.yaml")
    fix_router = ProviderRouter(
        uuid4(),
        [RouteCandidate(uuid4(), FixtureLLMProvider([cas]), "fixture", 0)],
        air_gap_mode=True,
    )
    fix_chunks = [
        c
        async for c in fix_router.stream_complete(
            CompletionRequest(model="fixture-echo-v1", prompt="Hello Sparkle")
        )
    ]
    assert len(fix_chunks) >= 1


# ---------------------------------------------------------------------------
# 2. Negative Exploit Cases: Non-Availability Errors, CancelledError, & health_probe
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_005_negative_non_availability_errors_never_wedge_half_open() -> None:
    """Negative: refusal/safety/schema/policy errors in HALF_OPEN clear probe_in_flight."""
    clock = _FakeClock()
    breaker, ws_id, cid = _trip_to_half_open(clock)

    assert breaker.can_attempt(ws_id, cid) is True
    assert breaker.can_attempt(ws_id, cid) is False
    breaker.record_failure(ws_id, cid, ProviderSafetyBlock("blocked"))
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.HALF_OPEN
    assert breaker.can_attempt(ws_id, cid) is True
    breaker.release_probe(ws_id, cid)

    prov = _ControllableProvider()
    router = ProviderRouter(
        ws_id, [RouteCandidate(cid, cast("LLMProvider", prov), "local", 0)], breakers=breaker
    )

    prov.stream_mode = "safety"
    with pytest.raises(ProviderSafetyBlock):
        async for _ in router.stream_complete(CompletionRequest(model="m", prompt="bad")):
            pass
    prov.stream_mode = "ok"
    recovered = [c async for c in router.stream_complete(CompletionRequest(model="m", prompt="ok"))]
    assert [c.delta for c in recovered] == ["ok"]

    breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
    clock.advance(10.0)
    prov.struct_mode = "refusal"
    with pytest.raises(ProviderRefusal):
        await router.generate_structured(
            StructuredRequest(model="m", prompt="bad", response_model=_OkModel)
        )
    prov.struct_mode = "ok"
    res = await router.generate_structured(
        StructuredRequest(model="m", prompt="ok", response_model=_OkModel)
    )
    assert res.parsed.ok is True

    breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
    clock.advance(10.0)
    prov.probe_mode = "policy"
    tool_req = ToolCallRequest(
        model="m",
        prompt="ping",
        tools=(ToolDefinition(name="p", description="p", parameters={"type": "object"}),),
    )
    with pytest.raises(ProviderPolicyError):
        await router.probe_tool_call(tool_req)
    prov.probe_mode = "ok"
    probe_res = await router.probe_tool_call(tool_req)
    assert probe_res.ttft_ms == 1.0

    breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
    clock.advance(10.0)
    prov.embed_mode = "policy"
    with pytest.raises(ProviderPolicyError):
        await router.embed_batch(EmbedBatchRequest(model="m", inputs=("x",)))
    prov.embed_mode = "ok"
    assert await router.embed_batch(EmbedBatchRequest(model="m", inputs=("x",))) == [[0.5, 0.5]]


@pytest.mark.asyncio
async def test_sec_agent_005_negative_cancellation_and_health_probe_never_wedge() -> None:
    """Negative: CancelledError and failing health_probe never leave probe_in_flight wedged."""
    clock = _FakeClock()
    breaker, ws_id, cid = _trip_to_half_open(clock)
    prov = _ControllableProvider()
    router = ProviderRouter(
        ws_id, [RouteCandidate(cid, cast("LLMProvider", prov), "local", 0)], breakers=breaker
    )

    prov.stream_mode = "hang"

    async def _consume_stream() -> None:
        async for _ in router.stream_complete(CompletionRequest(model="m", prompt="hi")):
            pass

    task = asyncio.create_task(_consume_stream())
    await prov.stream_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert prov.aclosed_count >= 1
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.HALF_OPEN
    prov.stream_mode = "ok"
    assert [
        c.delta async for c in router.stream_complete(CompletionRequest(model="m", prompt="hi"))
    ] == ["ok"]

    calls: list[tuple[str, asyncio.Event, Callable[[], Awaitable[object]]]] = [
        (
            "struct_mode",
            prov.struct_started,
            lambda: router.generate_structured(
                StructuredRequest(model="m", prompt="hi", response_model=_OkModel)
            ),
        ),
        (
            "probe_mode",
            prov.probe_started,
            lambda: router.probe_tool_call(
                ToolCallRequest(
                    model="m",
                    prompt="p",
                    tools=(
                        ToolDefinition(name="p", description="p", parameters={"type": "object"}),
                    ),
                )
            ),
        ),
        (
            "embed_mode",
            prov.embed_started,
            lambda: router.embed_batch(EmbedBatchRequest(model="m", inputs=("a",))),
        ),
    ]

    async def _run_coro(fn: Callable[[], Awaitable[object]]) -> object:
        return await fn()

    for mode_attr, evt, coro_fn in calls:
        breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
        clock.advance(10.0)
        evt.clear()
        setattr(prov, mode_attr, "hang")
        t: asyncio.Task[object] = asyncio.create_task(_run_coro(coro_fn))
        await evt.wait()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        setattr(prov, mode_attr, "ok")
        assert breaker.can_attempt(ws_id, cid) is True
        breaker.release_probe(ws_id, cid)

    breaker.record_failure(ws_id, cid, ProviderHTTPError("503", status=503))
    clock.advance(10.0)
    prov.health_mode = "unhealthy"
    assert (await router.health_probe()).ok is False
    prov.health_mode = "exc"
    assert (await router.health_probe()).ok is False
    prov.health_mode = "hang"
    prov.health_started.clear()
    ht = asyncio.create_task(router.health_probe())
    await prov.health_started.wait()
    ht.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ht
    prov.health_mode = "ok"
    assert (await router.health_probe()).ok is True
    assert breaker.get_state(ws_id, cid) == CircuitBreakerState.CLOSED


# ---------------------------------------------------------------------------
# 3 & 4. Parity, Probe Deadline TTL, Bounded Transition Log, & Concurrency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_005_parity_deadline_and_bounded_log() -> None:
    """Parity + Boundary: probe deadline expiry, bounded transition_log, and tenant isolation."""
    with pytest.raises(ValueError, match="probe_deadline_s"):
        CircuitBreaker(probe_deadline_s=0.0)
    with pytest.raises(ValueError, match="max_transition_log"):
        CircuitBreaker(max_transition_log=0)

    clock = _FakeClock()
    breaker = CircuitBreaker(
        failure_threshold=1,
        open_cooldown_s=5.0,
        probe_deadline_s=20.0,
        max_transition_log=10,
        clock=clock,
    )
    ws_a, ws_b, cid = uuid4(), uuid4(), uuid4()
    breaker.release_probe(ws_a, cid)

    breaker.record_failure(ws_a, cid, ProviderHTTPError("503", status=503))
    clock.advance(5.0)
    assert breaker.can_attempt(ws_a, cid) is True
    assert breaker.can_attempt(ws_a, cid) is False
    assert breaker.can_attempt(ws_b, cid) is True

    clock.advance(20.0)
    assert breaker.get_state(ws_a, cid) == CircuitBreakerState.HALF_OPEN
    assert breaker.can_attempt(ws_a, cid) is True

    # Manually flagged probe_in_flight without probe_started_at preserves slot until deadline
    manual_entry = breaker._get_entry(ws_a, cid)  # noqa: SLF001
    manual_entry.probe_started_at = None
    assert breaker.can_attempt(ws_a, cid) is False
    clock.advance(20.0)
    assert breaker.can_attempt(ws_a, cid) is True

    breaker.record_success(ws_a, cid)
    for _ in range(25):
        breaker.record_failure(ws_a, cid, ProviderHTTPError("503", status=503))
        clock.advance(5.0)
        assert breaker.can_attempt(ws_a, cid) is True
        breaker.record_success(ws_a, cid)
    assert len(breaker.transition_log) == 10


@pytest.mark.asyncio
async def test_sec_agent_005_concurrency_and_unsupported_probe_slot() -> None:
    """Boundary: tail cancellation aclose, unsupported probe_tool_call, and HALF_OPEN race."""
    clock = _FakeClock()
    breaker, ws_a, cid = _trip_to_half_open(clock)
    prov = _ControllableProvider()
    prov.stream_mode = "hang_tail"
    router = ProviderRouter(
        ws_a, [RouteCandidate(cid, cast("LLMProvider", prov), "local", 0)], breakers=breaker
    )

    async def _tail_cancel() -> None:
        async for _ in router.stream_complete(CompletionRequest(model="m", prompt="hi")):
            pass

    tail_task = asyncio.create_task(_tail_cancel())
    await prov.stream_started.wait()
    tail_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tail_task
    assert prov.aclosed_count >= 1

    cb_skip = CircuitBreaker(failure_threshold=1, open_cooldown_s=5.0, clock=clock)
    skip_id = uuid4()
    cb_skip.record_failure(ws_a, skip_id, ProviderHTTPError("503", status=503))
    clock.advance(5.0)
    r_skip = ProviderRouter(
        ws_a,
        [RouteCandidate(skip_id, cast("LLMProvider", _NoToolProbe()), "local", 0)],
        breakers=cb_skip,
    )
    with pytest.raises(ProviderPolicyError):
        await r_skip.probe_tool_call(
            ToolCallRequest(
                model="m",
                prompt="p",
                tools=(ToolDefinition(name="p", description="p", parameters={"type": "object"}),),
            )
        )
    assert cb_skip.can_attempt(ws_a, skip_id) is True

    prov_conc = _ControllableProvider()
    prov_conc.struct_mode = "hang"
    cb_conc, ws_c, cid_c = _trip_to_half_open(clock)
    r_conc = ProviderRouter(
        ws_c,
        [RouteCandidate(cid_c, cast("LLMProvider", prov_conc), "local", 0)],
        breakers=cb_conc,
    )
    t_first = asyncio.create_task(
        r_conc.generate_structured(
            StructuredRequest(model="m", prompt="1", response_model=_OkModel)
        )
    )
    await prov_conc.struct_started.wait()
    with pytest.raises(AllProvidersUnavailable):
        await r_conc.generate_structured(
            StructuredRequest(model="m", prompt="2", response_model=_OkModel)
        )
    t_first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t_first
    prov_conc.struct_mode = "ok"
    assert (
        await r_conc.generate_structured(
            StructuredRequest(model="m", prompt="3", response_model=_OkModel)
        )
    ).parsed.ok is True
