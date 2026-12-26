# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""GateRunner ephemeral token TTL alignment (up to 3600s) and finally revocation tests (KAN-892)."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text

from agent.context.transition_context import build_transition_context
from agent.gates.runner import (
    GateAttenuationViolationError,
    GateWorkerRunner,
    attest_gate_dispatch_attenuation,
    resolve_ephemeral_gate_ttl_seconds,
)
from database.models.mcp_ephemeral_token import McpEphemeralToken
from database.session import RLSSessionFactory
from kanban.security.ephemeral_mcp_tokens import (
    EPHEMERAL_TOKEN_PREFIX,
    introspect_and_consume_ephemeral_token,
)
from kanban.security.lemmas.attenuation import MAX_EPHEMERAL_TTL_NS
from kanban.tests.security.helpers import (
    create_agent,
    create_project,
    create_user,
    create_workspace,
)
from kanban.tests.security.test_internal_route_isolation import seed_bound_execution

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material for token hashing and internal HMAC."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _seed_running_invocation(  # noqa: PLR0913
    session: AsyncSession,
    *,
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    exec_id: uuid.UUID,
    agent_id: uuid.UUID,
    deadline_at: dt.datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Attach a running workflow_hook_invocations row for exec_id and return (inv_id, hook_id)."""
    hook_row = (
        await session.execute(
            text(
                "SELECT wth.id FROM workflow_transition_hooks wth "
                "JOIN agent_definitions ad ON ad.id = wth.agent_definition_id "
                "WHERE wth.workspace_id = :ws AND wth.project_id = :proj "
                "  AND ad.principal_id = :apid "
                "LIMIT 1"
            ),
            {"ws": ws_id, "proj": proj_id, "apid": agent_id},
        )
    ).one()
    hook_id: uuid.UUID = hook_row[0]
    inv_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO workflow_hook_invocations ("
            "  id, workspace_id, execution_id, hook_id, hook_kind, status, "
            "  started_at, deadline_at"
            ") VALUES ("
            "  :id, :ws, :exec_id, :hook_id, 'agent_interceptor', 'running', "
            "  clock_timestamp(), :dl"
            ")"
        ),
        {
            "id": inv_id,
            "ws": ws_id,
            "exec_id": exec_id,
            "hook_id": hook_id,
            "dl": deadline_at,
        },
    )
    return inv_id, hook_id


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_runner_ttl_alignment_and_finally_revocation_on_all_outcomes(  # noqa: PLR0915
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
) -> None:
    """Runner aligns TTL up to 3600s and guarantees try..finally revocation on all paths."""
    # 1. Pure TTL alignment helper checks
    assert resolve_ephemeral_gate_ttl_seconds(None) == 3600
    bool_val: Any = True
    assert resolve_ephemeral_gate_ttl_seconds(bool_val) == 3600
    assert resolve_ephemeral_gate_ttl_seconds("bad") == 3600  # type: ignore[arg-type]
    assert resolve_ephemeral_gate_ttl_seconds(float("nan")) == 1
    assert resolve_ephemeral_gate_ttl_seconds(float("inf")) == 1
    assert resolve_ephemeral_gate_ttl_seconds(-10) == 1
    assert resolve_ephemeral_gate_ttl_seconds(1500) == 2
    assert resolve_ephemeral_gate_ttl_seconds(1_800_000) == 1800
    assert resolve_ephemeral_gate_ttl_seconds(3_600_000) == 3600
    assert resolve_ephemeral_gate_ttl_seconds(7_200_000) == 3600

    # No-session-factory and safe-revocation exception edge cases
    runner_no_sf = GateWorkerRunner(session_factory=None)
    assert await runner_no_sf._mint_execution_ephemeral_token({}) is None  # noqa: SLF001
    await runner_no_sf._renew_execution_ephemeral_token(uuid.uuid4(), "tok", 1000)  # noqa: SLF001
    assert await runner_no_sf._revoke_execution_ephemeral_tokens(uuid.uuid4()) == 0  # noqa: SLF001
    runner_no_sf._revoke_execution_ephemeral_tokens = AsyncMock(  # type: ignore[method-assign]  # noqa: SLF001
        side_effect=RuntimeError("revoke boom")
    )
    await runner_no_sf._revoke_execution_ephemeral_tokens_safe(uuid.uuid4())  # noqa: SLF001

    # 2. AMEP pre-launch attestation allows 30m (1_800_000 ms) and 60m (3_600_000 ms)
    ws_id = await create_workspace(committed_db_session, name="WS-Runner-TTL")
    user_id = await create_user(
        committed_db_session, ws_id, handle="@urunner", display_name="User Runner"
    )
    agent_id = await create_agent(committed_db_session, ws_id, display_name="agt-runner")
    proj_id = await create_project(
        committed_db_session, ws_id, identifier="RUNR", name="Runner Proj"
    )
    for timeout_ms in (1_800_000, 3_600_000):
        ctx = build_transition_context(
            {"id": str(uuid.uuid4())},
            {"key": "RUNR-1"},
            {"slug": "reality-checker"},
        )
        res = attest_gate_dispatch_attenuation(
            ctx=ctx,
            execution={
                "id": str(uuid.uuid4()),
                "workspace_id": str(ws_id),
                "project_id": str(proj_id),
                "invoking_principal_id": str(user_id),
            },
            issue={"id": str(uuid.uuid4())},
            agent_def={"slug": "reality-checker", "agent_principal_id": str(agent_id)},
            timeout_ms=timeout_ms,
        )
        assert res.receipt.verdict == "PROVEN"
        ctx.destroy()

    ctx_bad = build_transition_context(
        {"id": str(uuid.uuid4())},
        {"key": "RUNR-2"},
        {"slug": "reality-checker"},
    )
    with pytest.raises(GateAttenuationViolationError) as exc_att:
        attest_gate_dispatch_attenuation(
            ctx=ctx_bad,
            execution={
                "id": str(uuid.uuid4()),
                "workspace_id": str(ws_id),
                "project_id": str(proj_id),
            },
            issue={"id": str(uuid.uuid4())},
            agent_def={"slug": "reality-checker"},
            payload={"ephemeral_claims": {"ttl_ns": MAX_EPHEMERAL_TTL_NS + 1}},
            timeout_ms=3_600_000,
        )
    assert exc_att.value.invariant_id == "AMEP_I5"
    ctx_bad.destroy()

    # 3. Live DB GateWorkerRunner.poll_once() across approve, timeout, cancel, exception
    sf = RLSSessionFactory(pg_worker_db)

    async def _run_outcome_case(mode: str) -> None:
        exec_id = await seed_bound_execution(
            committed_db_session,
            ws_id=ws_id,
            proj_id=proj_id,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            status="pending_async",
        )
        deadline = (
            dt.datetime.now(dt.UTC) + dt.timedelta(milliseconds=350)
            if mode == "timeout"
            else dt.datetime.now(dt.UTC) + dt.timedelta(seconds=1800)
        )
        await _seed_running_invocation(
            committed_db_session,
            ws_id=ws_id,
            proj_id=proj_id,
            exec_id=exec_id,
            agent_id=agent_id,
            deadline_at=deadline,
        )
        await committed_db_session.commit()

        runner = GateWorkerRunner(
            session_factory=sf,
            workspace_id=ws_id,
            admin_principal_id=user_id,
            heartbeat_interval_s=0.02,
            lease_ttl_s=60.0,
        )
        captured_tokens: list[str] = []

        async def _fake_dispatch(event: dict[str, Any]) -> None:
            tok = event.get("ephemeral_token")
            assert isinstance(tok, str)
            assert tok.startswith(EPHEMERAL_TOKEN_PREFIX)
            captured_tokens.append(tok)

            # While running, token MUST be active in DB
            async with sf.session(runner._build_admin_ctx(exec_id)) as check_s:  # noqa: SLF001
                intro = await introspect_and_consume_ephemeral_token(
                    check_s,
                    token=tok,
                    surface="agent",
                    consume_call=True,
                    tool_name="read_ticket",
                )
                assert intro.active is True
                await check_s.commit()

            if mode == "approve":
                await asyncio.sleep(0.05)  # allow heartbeat renewal tick
                return
            if mode == "timeout":
                await asyncio.sleep(1.0)
                return
            if mode == "cancel":
                raise asyncio.CancelledError
            if mode == "exception":
                msg = "Unexpected harness boom"
                raise RuntimeError(msg)

        runner.worker.handle_dispatch = AsyncMock(side_effect=_fake_dispatch)  # type: ignore[method-assign]
        runner.record_failure = AsyncMock()  # type: ignore[method-assign]

        if mode == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await runner.poll_once()
        else:
            await runner.poll_once()

        assert len(captured_tokens) == 1
        tok = captured_tokens[0]

        # Post-exit: token MUST be immediately revoked in DB regardless of outcome!
        row = (
            await committed_db_session.execute(
                select(McpEphemeralToken)
                .where(McpEphemeralToken.execution_id == exec_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert row.revoked_at is not None
        assert row.calls_used == 1

        post_intro = await introspect_and_consume_ephemeral_token(
            committed_db_session, token=tok, surface="agent", consume_call=False
        )
        assert post_intro.active is False
        assert post_intro.reason == "TOKEN_EXPIRED_OR_REVOKED"

        # Clean up running invocation so next case only claims its own row
        await committed_db_session.execute(
            text("UPDATE workflow_hook_invocations SET status = 'allowed' WHERE execution_id = :e"),
            {"e": exec_id},
        )
        await committed_db_session.commit()

    for outcome in ("approve", "timeout", "cancel", "exception"):
        await _run_outcome_case(outcome)
