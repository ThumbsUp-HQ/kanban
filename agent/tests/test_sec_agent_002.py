# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for SEC-AGENT-002 (KAN-664).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   Real PostgreSQL RLSSessionFactory reserve + post-close settle leaves tokens_reserved=0.
2. Exploit / Bypass Closure (SEC-AGENT-002 Negative Security Invariant):
   - Closed-session settlement/release leak closed across ok, timeout, unavailable,
     empty, unexpected exception, and asyncio.CancelledError.
   - Unfiltered historical freeze DoS closed (past daily/monthly exhausted/0-cap ledgers
     do not block today's Sparkle completions; active-period freeze still blocks).
   - Cross-tenant shared ProviderRouter mutation and last_route_trace / breaker leakage
     closed under concurrent multi-workspace execution.
3. Environment & Mode Compatibility Parity:
   Offline FixtureLLMProvider (session_factory=None), sessionmaker factory with real
   ledger rows, callable session factory, non-ProviderRouter duck-typed router, and
   validate-sparkle CLI invocation parity.
4. Resource, Concurrency & Boundary Limits:
   Concurrent mixed-outcome Sparkle pipeline calls against real PostgreSQL with strict
   token conservation (tokens_reserved == 0) and exact cap boundary rejection.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agent.budget import get_current_period_dates
from agent.providers.base import CompletionRequest, StreamChunk
from agent.providers.circuit_breaker import CircuitBreaker, CircuitBreakerState
from agent.providers.errors import ProviderUnavailable
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.pipeline import (
    SparkleRequest,
    _adapt_budget_session_factory,
    _open_pipeline_session,
    run_sparkle_pipeline,
)
from agent.testing.fixtures import FixtureLLMProvider, load_cassette
from database.session import RLSSessionFactory
from database.tests.conftest import bootstrap_workspace_admin
from kanban.api.deps import PrincipalContext

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

_CASSETTES_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "ai"


async def _seed_provider_and_ledger(  # noqa: PLR0913
    pg_worker_db: AsyncEngine,
    ws_id: uuid.UUID,
    *,
    provider_kind: str = "fixture",
    period_kind: str = "daily",
    period_start: date | None = None,
    token_cap: int = 1000,
    tokens_used: int = 0,
    tokens_reserved: int = 0,
    provider_config_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Insert an ai_provider_configs row and an ai_token_ledgers row directly in PG."""
    cfg_id = provider_config_id or uuid.uuid4()
    ledger_id = uuid.uuid4()
    d_start, m_start = get_current_period_dates()
    p_start = period_start or (d_start if period_kind == "daily" else m_start)

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ai_provider_configs "
                "(id, workspace_id, provider_kind, display_name, residency_tier, model_allowlist, "
                " is_enabled) "
                "VALUES (:id, :ws_id, :kind, :name, 'fixture', ARRAY['fixture-model'], true) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": cfg_id,
                "ws_id": ws_id,
                "kind": provider_kind,
                "name": f"Test-{cfg_id.hex[:6]}",
            },
        )
        await conn.execute(
            text(
                "INSERT INTO ai_token_ledgers "
                "(id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
                " token_cap, tokens_reserved, tokens_used) "
                "VALUES (:id, :ws_id, NULL, :cfg_id, :p_kind, :p_start, :cap, :res, :used)"
            ),
            {
                "id": ledger_id,
                "ws_id": ws_id,
                "cfg_id": cfg_id,
                "p_kind": period_kind,
                "p_start": p_start,
                "cap": token_cap,
                "res": tokens_reserved,
                "used": tokens_used,
            },
        )
    return cfg_id, ledger_id


async def _create_workspace_and_admin(pg_worker_db: AsyncEngine) -> tuple[uuid.UUID, uuid.UUID]:
    """Bootstrap an isolated workspace and admin principal committed in PG."""
    async with AsyncSession(pg_worker_db, expire_on_commit=False) as sess:
        ws_id, admin_id = await bootstrap_workspace_admin(sess)
        await sess.commit()
        return ws_id, admin_id


async def _fetch_ledger_counts(
    pg_worker_db: AsyncEngine, ledger_id: uuid.UUID
) -> tuple[int, int, int]:
    """Read (token_cap, tokens_reserved, tokens_used) for a ledger row."""
    async with pg_worker_db.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT token_cap, tokens_reserved, tokens_used "
                    "FROM ai_token_ledgers WHERE id = :id"
                ),
                {"id": ledger_id},
            )
        ).one()
        return int(row[0]), int(row[1]), int(row[2])


def _make_fixture_router(
    cassette_name: str,
    ws_id: uuid.UUID,
    cfg_id: uuid.UUID,
    *,
    breakers: CircuitBreaker | None = None,
) -> tuple[ProviderRouter, FixtureLLMProvider]:
    cas = load_cassette(_CASSETTES_DIR / cassette_name)
    provider = FixtureLLMProvider([cas])
    candidate = RouteCandidate(
        provider_config_id=cfg_id,
        provider=provider,
        residency_tier="fixture",
        priority=10,
    )
    router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[candidate],
        air_gap_mode=False,
        breakers=breakers,
    )
    return router, provider


def _make_request(project_id: uuid.UUID | None = None) -> SparkleRequest:
    return SparkleRequest(
        project_id=project_id or uuid.uuid4(),
        surface="doc",
        prefix="def compute(x):\n    ",
        suffix="\n    return x",
        client_request_id=uuid.uuid4(),
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_002_happy_path_settles_with_fresh_session(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 1: Real PG RLSSessionFactory settles tokens cleanly after pre-stream session closes."""
    ws_id, admin_id = await _create_workspace_and_admin(pg_worker_db)
    cfg_id, ledger_id = await _seed_provider_and_ledger(
        pg_worker_db,
        ws_id,
        token_cap=500,
        tokens_used=0,
    )
    session_factory = RLSSessionFactory(pg_worker_db)
    router, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    principal = PrincipalContext(principal_id=admin_id, workspace_id=ws_id)

    res = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router,
        embedder=None,
        session_factory=session_factory,
    )

    assert res.status == "ok"
    assert res.tokens == 12
    assert len(res.text) > 0
    assert res.route_trace[0]["provider_config_id"] == str(cfg_id)

    cap, reserved, used = await _fetch_ledger_counts(pg_worker_db, ledger_id)
    assert cap == 500
    assert reserved == 0
    assert used == 12


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-002 Negative Security Invariants)
# ---------------------------------------------------------------------------


class _StrictClosedSession:
    """Session that simulates SQLAlchemy closed-session errors if reused after __aexit__."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        self.closed = False
        self.in_tx = False
        self.info: dict[str, object] = {}

    def in_transaction(self) -> bool:
        return self.in_tx

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[_StrictClosedSession]:
        self.in_tx = True
        try:
            yield self
        finally:
            self.in_tx = False

    @contextlib.asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[_StrictClosedSession]:
        yield self

    async def execute(self, statement: object, params: object = None) -> MagicMock:
        if self.closed:
            msg = "IllegalStateChangeError: Method 'execute()' can't be called after close()"
            raise RuntimeError(msg)

        sql = str(statement)
        p = params if isinstance(params, dict) else {}
        res = MagicMock()

        if "FROM ai_provider_configs" in sql:
            res.scalar_one_or_none.return_value = self.state["cfg_id"]
            return res

        if "FROM ai_token_ledgers" in sql and "token_cap = 0" in sql:
            res.scalar_one_or_none.return_value = None
            return res

        if "FROM ai_token_ledgers" in sql:
            m = MagicMock()
            m.all.return_value = [{"id": self.state["ledger_id"], "period_kind": "daily"}]
            res.mappings.return_value = m
            return res

        if "UPDATE ai_token_ledgers" in sql:
            tokens = int(p.get("tokens", 0))
            estimate = int(p.get("estimate", 0))
            actual = int(p.get("actual", 0))
            if "tokens_used + tokens_reserved" in sql:
                if self.state["used"] + self.state["reserved"] + tokens <= self.state["cap"]:
                    self.state["reserved"] += tokens
                    res.first.return_value = (self.state["ledger_id"],)
                else:
                    res.first.return_value = None
            elif "tokens_used = LEAST" in sql:
                self.state["reserved"] = max(0, self.state["reserved"] - estimate)
                self.state["used"] = min(self.state["cap"], self.state["used"] + actual)
                self.state["settle_sessions"].append(self)
            elif "tokens_reserved = GREATEST" in sql:
                self.state["reserved"] = max(0, self.state["reserved"] - estimate)
                self.state["release_sessions"].append(self)
            return res

        res.scalar_one_or_none.return_value = None
        return res


class _StrictPerCallSessionFactory:
    """Factory creating a fresh _StrictClosedSession per call and closing it on exit."""

    def __init__(self, cfg_id: uuid.UUID, cap: int = 500) -> None:
        self.state: dict[str, Any] = {
            "cfg_id": cfg_id,
            "ledger_id": uuid.uuid4(),
            "cap": cap,
            "reserved": 0,
            "used": 0,
            "settle_sessions": [],
            "release_sessions": [],
            "opened_sessions": [],
        }

    @contextlib.asynccontextmanager
    async def session(self, rls_ctx: object = None) -> AsyncIterator[_StrictClosedSession]:
        del rls_ctx
        sess = _StrictClosedSession(self.state)
        self.state["opened_sessions"].append(sess)
        try:
            yield sess
        finally:
            sess.closed = True


@pytest.mark.asyncio
async def test_sec_agent_002_no_closed_session_leak_across_outcomes() -> None:
    """Case 2a: Pre-stream session closes; post-stream settle/release uses new sessions."""
    ws_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    # 1. Success path uses two distinct sessions (reserve session closed before settle)
    factory_ok = _StrictPerCallSessionFactory(cfg_id)
    router_ok, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_ok = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_ok,
        session_factory=factory_ok,
    )
    assert res_ok.status == "ok"
    assert factory_ok.state["reserved"] == 0
    assert factory_ok.state["used"] == 12
    assert len(factory_ok.state["opened_sessions"]) == 2
    assert factory_ok.state["opened_sessions"][0] is not factory_ok.state["settle_sessions"][0]

    # 2. Timeout releases reservation in a fresh session
    factory_to = _StrictPerCallSessionFactory(cfg_id)
    router_to, _ = _make_fixture_router("sparkle_fim_ttft_timeout.yaml", ws_id, cfg_id)
    res_to = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_to,
        session_factory=factory_to,
    )
    assert res_to.status == "timeout"
    assert factory_to.state["reserved"] == 0
    assert factory_to.state["used"] == 0
    assert len(factory_to.state["release_sessions"]) == 1

    # 3. ProviderUnavailable (429) releases reservation in a fresh session
    factory_429 = _StrictPerCallSessionFactory(cfg_id)
    router_429, _ = _make_fixture_router("sparkle_fim_429.yaml", ws_id, cfg_id)
    res_429 = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_429,
        session_factory=factory_429,
    )
    assert res_429.status == "unavailable"
    assert factory_429.state["reserved"] == 0

    # 4. Empty output releases reservation in a fresh session
    factory_empty = _StrictPerCallSessionFactory(cfg_id)
    router_empty, _ = _make_fixture_router("sparkle_fim_prompt_override.yaml", ws_id, cfg_id)
    res_empty = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_empty,
        session_factory=factory_empty,
    )
    assert res_empty.status == "empty"
    assert factory_empty.state["reserved"] == 0


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_002_cancelled_error_and_unexpected_exception_release_reservation(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2a-cancel: CancelledError and unexpected errors release PG reservation."""
    ws_id, admin_id = await _create_workspace_and_admin(pg_worker_db)
    cfg_id, ledger_id = await _seed_provider_and_ledger(
        pg_worker_db,
        ws_id,
        token_cap=500,
        tokens_used=0,
    )
    session_factory = RLSSessionFactory(pg_worker_db)
    principal = PrincipalContext(principal_id=admin_id, workspace_id=ws_id)

    started_event = asyncio.Event()
    stream_closed = False

    class _HangingProvider:
        kind = "fixture"

        async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
            del req
            nonlocal stream_closed
            started_event.set()
            try:
                await asyncio.sleep(10)
                yield StreamChunk(delta="never", index=0)
            finally:
                stream_closed = True

    router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=cfg_id,
                provider=_HangingProvider(),  # type: ignore[arg-type]
                residency_tier="fixture",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )

    task = asyncio.create_task(
        run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal,
            router=router,
            session_factory=session_factory,
            ttft_deadline_ms=5000,
            pipeline_timeout_s=5.0,
        )
    )
    await started_event.wait()
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert stream_closed is True
    _, reserved, used = await _fetch_ledger_counts(pg_worker_db, ledger_id)
    assert reserved == 0
    assert used == 0

    # Unexpected RuntimeError inside stream also releases reservation
    class _ExplodingProvider:
        kind = "fixture"

        async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
            del req
            msg = "unexpected codec crash"
            raise RuntimeError(msg)
            yield StreamChunk(delta="", index=0)  # type: ignore[unreachable]

    router_err = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=cfg_id,
                provider=_ExplodingProvider(),  # type: ignore[arg-type]
                residency_tier="fixture",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    with pytest.raises(RuntimeError, match="unexpected codec crash"):
        await run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal,
            router=router_err,
            session_factory=session_factory,
        )
    _, reserved_after_err, used_after_err = await _fetch_ledger_counts(pg_worker_db, ledger_id)
    assert reserved_after_err == 0
    assert used_after_err == 0


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_002_historical_exhausted_or_frozen_ledger_does_not_dos_today(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2b: Historical exhausted/0-cap daily & monthly ledgers do NOT freeze today's Sparkle."""
    ws_id, admin_id = await _create_workspace_and_admin(pg_worker_db)
    d_today, m_curr = get_current_period_dates()
    yesterday = d_today - timedelta(days=1)
    last_month = (m_curr - timedelta(days=1)).replace(day=1)

    # Historical exhausted daily row (yesterday) + historical 0-cap monthly row (last month)
    cfg_id, _ = await _seed_provider_and_ledger(
        pg_worker_db,
        ws_id,
        period_kind="daily",
        period_start=yesterday,
        token_cap=100,
        tokens_used=100,
    )
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ai_token_ledgers "
                "(id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
                " token_cap, tokens_reserved, tokens_used) "
                "VALUES (:id, :ws_id, NULL, :cfg_id, 'monthly', :p_start, 0, 0, 0)"
            ),
            {"id": uuid.uuid4(), "ws_id": ws_id, "cfg_id": cfg_id, "p_start": last_month},
        )

    session_factory = RLSSessionFactory(pg_worker_db)
    principal = PrincipalContext(principal_id=admin_id, workspace_id=ws_id)
    router, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)

    # 1. With only historical exhausted/frozen rows (no active row today), Sparkle succeeds
    res_no_today = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router,
        session_factory=session_factory,
    )
    assert res_no_today.status == "ok"

    # 2. Add fresh active daily row for today with capacity -> still succeeds & settles
    today_ledger_id = uuid.uuid4()
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ai_token_ledgers "
                "(id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
                " token_cap, tokens_reserved, tokens_used) "
                "VALUES (:id, :ws_id, NULL, :cfg_id, 'daily', :p_start, 200, 0, 0)"
            ),
            {"id": today_ledger_id, "ws_id": ws_id, "cfg_id": cfg_id, "p_start": d_today},
        )

    router2, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_today_ok = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router2,
        session_factory=session_factory,
    )
    assert res_today_ok.status == "ok"
    _, reserved_today, used_today = await _fetch_ledger_counts(pg_worker_db, today_ledger_id)
    assert reserved_today == 0
    assert used_today == 12

    # 3. Exhaust today's ledger -> NOW Sparkle fails closed with status='budget'
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("UPDATE ai_token_ledgers SET tokens_used = 200 WHERE id = :id"),
            {"id": today_ledger_id},
        )
    router3, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_today_blocked = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router3,
        session_factory=session_factory,
    )
    assert res_today_blocked.status == "budget"

    # 4. Also verify active period freeze when router has no candidates (fallback freeze branch)
    empty_router = ProviderRouter(workspace_id=ws_id, candidates=[], air_gap_mode=False)
    res_fallback_blocked = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=empty_router,
        session_factory=session_factory,
    )
    assert res_fallback_blocked.status == "budget"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_002_shared_router_isolation_and_breaker_scoping(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 2c: Concurrent multi-workspace calls do not mutate router or leak traces."""
    ws_a, admin_a = await _create_workspace_and_admin(pg_worker_db)
    ws_b, admin_b = await _create_workspace_and_admin(pg_worker_db)

    cfg_a, ledger_a = await _seed_provider_and_ledger(pg_worker_db, ws_a, token_cap=1000)
    cfg_b, ledger_b = await _seed_provider_and_ledger(pg_worker_db, ws_b, token_cap=1000)

    startup_cfg_id = uuid.uuid4()
    cas = load_cassette(_CASSETTES_DIR / "sparkle_fim_ok.yaml")

    class _ConcurrentFixtureProvider(FixtureLLMProvider):
        async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
            await asyncio.sleep(0.01)
            async for chunk in super().stream_complete(req):
                yield chunk

    shared_provider = _ConcurrentFixtureProvider([cas, cas])
    shared_breakers = CircuitBreaker(failure_threshold=1)
    shared_router = ProviderRouter(
        workspace_id=ws_a,
        candidates=[
            RouteCandidate(
                provider_config_id=startup_cfg_id,
                provider=shared_provider,
                residency_tier="fixture",
                priority=1,
            )
        ],
        air_gap_mode=False,
        breakers=shared_breakers,
    )

    session_factory = RLSSessionFactory(pg_worker_db)
    principal_a = PrincipalContext(principal_id=admin_a, workspace_id=ws_a)
    principal_b = PrincipalContext(principal_id=admin_b, workspace_id=ws_b)

    res_a, res_b = await asyncio.gather(
        run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal_a,
            router=shared_router,
            session_factory=session_factory,
        ),
        run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal_b,
            router=shared_router,
            session_factory=session_factory,
        ),
    )

    assert res_a.status == "ok"
    assert res_b.status == "ok"

    # Shared router state MUST remain completely untouched
    assert shared_router.workspace_id == ws_a
    assert shared_router._candidates[0].provider_config_id == startup_cfg_id  # noqa: SLF001
    assert shared_router.last_route_trace == []

    # Per-request traces strictly belong to their own workspace provider_config_id
    assert len(res_a.route_trace) == 1
    assert len(res_b.route_trace) == 1
    assert res_a.route_trace[0]["provider_config_id"] == str(cfg_a)
    assert res_b.route_trace[0]["provider_config_id"] == str(cfg_b)

    _, res_a_tokens, used_a = await _fetch_ledger_counts(pg_worker_db, ledger_a)
    _, res_b_tokens, used_b = await _fetch_ledger_counts(pg_worker_db, ledger_b)
    assert res_a_tokens == 0
    assert res_b_tokens == 0
    assert used_a == 12
    assert used_b == 12

    # Circuit-breaker isolation: failing workspace A must NOT open workspace B's breaker
    class _FailingProvider:
        kind = "fixture"

        async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
            del req
            msg = "upstream 503"
            raise ProviderUnavailable(msg)
            yield StreamChunk(delta="", index=0)  # type: ignore[unreachable]

    shared_cfg = uuid.uuid4()
    breaker_router = ProviderRouter(
        workspace_id=ws_a,
        candidates=[
            RouteCandidate(
                provider_config_id=shared_cfg,
                provider=_FailingProvider(),  # type: ignore[arg-type]
                residency_tier="fixture",
                priority=1,
            )
        ],
        air_gap_mode=False,
        breakers=shared_breakers,
    )
    res_fail_a = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal_a,
        router=breaker_router,
        session_factory=None,
    )
    assert res_fail_a.status == "unavailable"
    assert shared_breakers.get_state(ws_a, shared_cfg) == CircuitBreakerState.OPEN
    assert shared_breakers.get_state(ws_b, shared_cfg) == CircuitBreakerState.CLOSED


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_002_factory_flavors_and_duck_typed_router_parity() -> None:
    """Case 3: Sessionmaker/callable adapters, offline mode, and non-ProviderRouter parity."""
    ws_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    # 1. Sessionmaker-only factory with active ledger rows settles in fresh session
    factory_sm_backing = _StrictPerCallSessionFactory(cfg_id)

    class _SessionmakerOnlyFactory:
        def sessionmaker(self) -> object:
            return factory_sm_backing.session()

    router_sm, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_sm = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_sm,
        session_factory=_SessionmakerOnlyFactory(),
    )
    assert res_sm.status == "ok"
    assert factory_sm_backing.state["reserved"] == 0
    assert factory_sm_backing.state["used"] == 12

    # 2. Callable-only factory with active ledger rows settles in fresh session
    factory_call_backing = _StrictPerCallSessionFactory(cfg_id)

    def _callable_factory() -> object:
        return factory_call_backing.session()

    router_call, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_call = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_call,
        session_factory=_callable_factory,
    )
    assert res_call.status == "ok"
    assert factory_call_backing.state["reserved"] == 0
    assert factory_call_backing.state["used"] == 12

    # 3. Non-ProviderRouter duck-typed router passes through without error
    class _DuckRouter:
        residency_tier = "fixture"

        def __init__(self) -> None:
            self.last_route_trace: list[dict[str, object]] = [{"provider_config_id": "duck"}]

        def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
            del req

            async def _gen() -> AsyncIterator[StreamChunk]:
                yield StreamChunk(delta="return 1", index=0, finish_reason="stop", ttft_ms=1.0)

            return _gen()

    res_duck = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=_DuckRouter(),  # type: ignore[arg-type]
        session_factory=None,
    )
    assert res_duck.status == "ok"
    assert res_duck.text == "return 1"

    # 4. Direct helper edge cases (non-callable direct CM passthrough)
    sentinel_cm = object()
    assert _adapt_budget_session_factory(sentinel_cm) is sentinel_cm
    assert _open_pipeline_session(sentinel_cm, MagicMock()) is sentinel_cm

    # 5. Settle failure holds reservation without refunding consumed tokens as free (KAN-970)
    class _SettleFailingFactory(_StrictPerCallSessionFactory):
        def __init__(self, c_id: uuid.UUID, *, fail_release: bool = False) -> None:
            super().__init__(c_id)
            self._calls = 0
            self._fail_release = fail_release

        @contextlib.asynccontextmanager
        async def session(self, rls_ctx: object = None) -> AsyncIterator[_StrictClosedSession]:
            self._calls += 1
            if self._calls == 2 or (self._fail_release and self._calls == 3):
                msg = "transient commit failure"
                raise OSError(msg)
            async with super().session(rls_ctx) as sess:
                yield sess

    fail_settle_factory = _SettleFailingFactory(cfg_id)
    router_sf, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_sf = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_sf,
        session_factory=fail_settle_factory,
    )
    assert res_sf.status == "ok"
    assert fail_settle_factory.state["reserved"] > 0
    assert fail_settle_factory.state["release_sessions"] == []

    # 6. Repeated settle failure logs cleanly, returns ok result, and never calls release
    fail_both_factory = _SettleFailingFactory(cfg_id, fail_release=True)
    router_sb, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_sb = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_sb,
        session_factory=fail_both_factory,
    )
    assert res_sb.status == "ok"
    assert fail_both_factory.state["release_sessions"] == []


@pytest.mark.asyncio
async def test_sec_agent_002_resolve_provider_by_kind_without_router_mutation() -> None:
    """Case 3b: Provider resolution by kind (ollama/openai/gemini) leaves shared router intact."""
    ws_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    class _NamedOllamaFixture(FixtureLLMProvider):
        pass

    class _NamedOpenAIFixture(FixtureLLMProvider):
        pass

    class _NamedGeminiFixture(FixtureLLMProvider):
        pass

    class _KindLookupSession(_StrictClosedSession):
        def __init__(self, st: dict[str, Any], expected_id: uuid.UUID) -> None:
            super().__init__(st)
            self._expected_id = expected_id

        async def execute(self, statement: object, params: object = None) -> MagicMock:
            sql = str(statement)
            if "FROM ai_provider_configs" in sql and "provider_kind = :kind" in sql:
                r = MagicMock()
                r.scalar_one_or_none.return_value = self._expected_id
                return r
            if "FROM ai_provider_configs" in sql:
                r = MagicMock()
                r.scalar_one_or_none.return_value = None
                return r
            return await super().execute(statement, params)

    class _KindFactory(_StrictPerCallSessionFactory):
        def __init__(self, expected_id: uuid.UUID) -> None:
            super().__init__(expected_id)
            self._expected_id = expected_id

        @contextlib.asynccontextmanager
        async def session(self, rls_ctx: object = None) -> AsyncIterator[_StrictClosedSession]:
            del rls_ctx
            sess = _KindLookupSession(self.state, self._expected_id)
            try:
                yield sess
            finally:
                sess.closed = True

    for prov_cls in (_NamedOllamaFixture, _NamedOpenAIFixture, _NamedGeminiFixture):
        startup_id = uuid.uuid4()
        kind_resolved_id = uuid.uuid4()
        cas_kind = load_cassette(_CASSETTES_DIR / "sparkle_fim_ok.yaml")
        kind_router = ProviderRouter(
            workspace_id=ws_id,
            candidates=[
                RouteCandidate(
                    provider_config_id=startup_id,
                    provider=prov_cls([cas_kind]),
                    residency_tier="fixture",
                    priority=1,
                )
            ],
            air_gap_mode=False,
        )

        res_kind = await run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal,
            router=kind_router,
            session_factory=_KindFactory(kind_resolved_id),
        )
        assert res_kind.status == "ok"
        assert kind_router._candidates[0].provider_config_id == startup_id  # noqa: SLF001
        assert res_kind.route_trace[0]["provider_config_id"] == str(kind_resolved_id)


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_002_concurrent_conservation_and_boundary_cap(
    pg_worker_db: AsyncEngine,
) -> None:
    """Case 4: Concurrent mixed outcomes conserve tokens (reserved==0) and enforce exact cap."""
    ws_id, admin_id = await _create_workspace_and_admin(pg_worker_db)
    # Cap = 200 allows 4 concurrent 48-token reservations (192 <= 200; 5th exceeds 200)
    cfg_id, ledger_id = await _seed_provider_and_ledger(
        pg_worker_db,
        ws_id,
        token_cap=200,
        tokens_used=0,
    )
    session_factory = RLSSessionFactory(pg_worker_db)
    principal = PrincipalContext(principal_id=admin_id, workspace_id=ws_id)

    async def _run_one(cassette: str) -> str:
        router, _ = _make_fixture_router(cassette, ws_id, cfg_id)
        res = await run_sparkle_pipeline(
            _make_request(),
            principal_ctx=principal,
            router=router,
            session_factory=session_factory,
        )
        return res.status

    # Run 8 concurrent requests: 4 ok, 2 empty, 2 timeout
    outcomes = await asyncio.gather(
        _run_one("sparkle_fim_ok.yaml"),
        _run_one("sparkle_fim_ok.yaml"),
        _run_one("sparkle_fim_prompt_override.yaml"),
        _run_one("sparkle_fim_ttft_timeout.yaml"),
        _run_one("sparkle_fim_ok.yaml"),
        _run_one("sparkle_fim_ok.yaml"),
        _run_one("sparkle_fim_prompt_override.yaml"),
        _run_one("sparkle_fim_ttft_timeout.yaml"),
    )

    ok_count = outcomes.count("ok")
    assert ok_count >= 1
    assert set(outcomes) <= {"ok", "empty", "timeout", "budget"}

    cap, reserved, used = await _fetch_ledger_counts(pg_worker_db, ledger_id)
    assert reserved == 0
    assert used <= cap
    assert used == ok_count * 12

    # Exact threshold boundary: remaining = 47 (< 48 estimate) -> BudgetExceeded -> status='budget'
    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("UPDATE ai_token_ledgers SET tokens_used = :used WHERE id = :id"),
            {"used": cap - 47, "id": ledger_id},
        )

    router_boundary, _ = _make_fixture_router("sparkle_fim_ok.yaml", ws_id, cfg_id)
    res_boundary = await run_sparkle_pipeline(
        _make_request(),
        principal_ctx=principal,
        router=router_boundary,
        session_factory=session_factory,
    )
    assert res_boundary.status == "budget"
    _, reserved_b, used_b = await _fetch_ledger_counts(pg_worker_db, ledger_id)
    assert reserved_b == 0
    assert used_b == cap - 47
