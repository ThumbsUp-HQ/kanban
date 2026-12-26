# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and lifecycle tests for 60m (3600s) ephemeral gate MCP tokens (KAN-892)."""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from sqlalchemy import text

from database.session import RLSSessionFactory
from kanban.api.problems import ProblemException
from kanban.app import create_app, create_internal_app
from kanban.security.ephemeral_mcp_tokens import (
    EPHEMERAL_TOKEN_PREFIX,
    MAX_EPHEMERAL_TTL_SECONDS,
    introspect_and_consume_ephemeral_token,
    mint_ephemeral_token,
    renew_ephemeral_token,
    revoke_ephemeral_tokens_by_execution,
    verify_ephemeral_delegation_chain,
)
from kanban.security.lemmas.attenuation import (
    ALLOWED_EPHEMERAL_TOOLS,
    MAX_EPHEMERAL_TTL_NS,
    DelegationAttenuationError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import Capability
from kanban.security.service_auth import create_internal_service_auth_header
from kanban.settings import Settings
from kanban.tests.security.helpers import (
    create_agent,
    create_project,
    create_user,
    create_workspace,
)
from kanban.tests.security.test_internal_route_isolation import seed_bound_execution

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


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
    deadline_at: dt.datetime | None,
    output_json: dict[str, Any] | None = None,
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
            "  started_at, deadline_at, output_json"
            ") VALUES ("
            "  :id, :ws, :exec_id, :hook_id, 'agent_interceptor', 'running', "
            "  clock_timestamp(), :dl, CAST(:out AS jsonb)"
            ")"
        ),
        {
            "id": inv_id,
            "ws": ws_id,
            "exec_id": exec_id,
            "hook_id": hook_id,
            "dl": deadline_at,
            "out": json.dumps(output_json) if output_json is not None else None,
        },
    )
    return inv_id, hook_id


@pytest.mark.asyncio
@pytest.mark.parametrize("ttl_seconds", [1800, 3600])
async def test_positive_long_gate_30m_and_60m_mint_and_amep_past_120s(
    db_session: AsyncSession,
    ttl_seconds: int,
) -> None:
    """Positive: 1800s (30m) & 3600s (60m) tokens mint, introspect, and pass AMEP past 120s."""
    assert MAX_EPHEMERAL_TTL_SECONDS == 3600
    assert MAX_EPHEMERAL_TTL_NS == 3_600_000_000_000

    ws_id = await create_workspace(db_session, name=f"WS-TTL-{ttl_seconds}")
    user_id = await create_user(db_session, ws_id, handle=f"@u{ttl_seconds}", display_name="User")
    agent_id = await create_agent(db_session, ws_id, display_name=f"agt-{ttl_seconds}")
    proj_id = await create_project(
        db_session, ws_id, identifier=f"T{ttl_seconds}"[:4], name="TTL Proj"
    )
    exec_id = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )

    record, token = await mint_ephemeral_token(
        db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["search_tickets", "read_ticket", "search_knowledge", "read_doc"],
        ttl_seconds=ttl_seconds,
        max_calls=10,
    )
    assert token.startswith(EPHEMERAL_TOKEN_PREFIX)
    delta_s = (record.expires_at - record.created_at).total_seconds()
    assert ttl_seconds - 2 <= delta_s <= ttl_seconds

    # Verify AMEP I1..I6 passes well past the legacy 120s mark (e.g. 1500s / 3500s elapsed).
    probe_now = record.created_at + dt.timedelta(seconds=ttl_seconds - 100)
    verify_ephemeral_delegation_chain(
        token_fingerprint=fingerprint_token_12(token),
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=record.allowed_tools,
        max_calls=record.max_calls,
        calls_used=0,
        expires_at=record.expires_at,
        surface="agent",
        tool_name="read_ticket",
        issued_at_utc=record.created_at,
        now_utc=probe_now,
    )

    # Read tools allowed on agent/docs; write tools and admin surface strictly denied.
    res_agent = await introspect_and_consume_ephemeral_token(
        db_session, token=token, surface="agent", consume_call=True, tool_name="read_ticket"
    )
    assert res_agent.active is True
    assert res_agent.calls_used == 1

    res_admin = await introspect_and_consume_ephemeral_token(
        db_session, token=token, surface="admin", consume_call=False
    )
    assert res_admin.active is False
    assert res_admin.reason == "SURFACE_KEY_MISMATCH"

    for write_tool in ("create_ticket", "update_ticket", "delete_ticket", "transition_ticket"):
        res_write = await introspect_and_consume_ephemeral_token(
            db_session, token=token, surface="agent", consume_call=True, tool_name=write_tool
        )
        assert res_write.active is False
        assert res_write.reason == "EPHEMERAL_TOOL_FORBIDDEN"


@pytest.mark.asyncio
async def test_negative_ttl_bounds_bool_rejection_and_amep_3600s_ceiling(
    db_session: AsyncSession,
) -> None:
    """Negative: >3600, <=0, and bool ttl_seconds fail closed; >3600s AMEP chain fails I5."""
    ws_id = await create_workspace(db_session, name="WS-TTL-Neg")
    user_id = await create_user(db_session, ws_id, handle="@uneg", display_name="User Neg")
    agent_id = await create_agent(db_session, ws_id, display_name="agt-neg")
    proj_id = await create_project(db_session, ws_id, identifier="TNEG", name="TTL Neg")
    exec_id = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )

    bad_ttls: list[Any] = [3601, 7200, 0, -1, -300, True, False]
    for bad_ttl in bad_ttls:
        with pytest.raises(ProblemException) as exc:
            await mint_ephemeral_token(
                db_session,
                workspace_id=ws_id,
                execution_id=exec_id,
                invoking_principal_id=user_id,
                agent_principal_id=agent_id,
                project_id=proj_id,
                ttl_seconds=bad_ttl,
            )
        assert exc.value.status == 422
        assert exc.value.code == "INVALID_EXPIRATION"

    for bad_calls in (True, False, 0, 26):
        with pytest.raises(ProblemException) as exc_calls:
            await mint_ephemeral_token(
                db_session,
                workspace_id=ws_id,
                execution_id=exec_id,
                invoking_principal_id=user_id,
                agent_principal_id=agent_id,
                project_id=proj_id,
                max_calls=bad_calls,
            )
        assert exc_calls.value.status == 422
        assert exc_calls.value.code == "INVALID_CALL_BUDGET"

    # AMEP attenuation rejects > 3600s (3600s + 1ns) with exact updated invariant message.
    now_ns = 10_000_000_000
    root = DelegationStep(
        step_kind="workflow_execution",
        credential_id=exec_id,
        token_fingerprint_12=None,
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
        remaining_calls=25,
        expires_at_mono_ns=now_ns + 7_200_000_000_000,
        depth=0,
        max_depth=4,
        active=True,
    )
    over_cap = DelegationStep(
        step_kind="ephemeral_token",
        credential_id=exec_id,
        token_fingerprint_12=fingerprint_token_12("over-3600s-tok"),
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=5,
        issued_at_mono_ns=now_ns,
        expires_at_mono_ns=now_ns + MAX_EPHEMERAL_TTL_NS + 1,
        depth=1,
        max_depth=4,
        active=True,
    )
    with pytest.raises(DelegationAttenuationError) as exc_i5:
        verify_attenuation_chain((root, over_cap), now_mono_ns=now_ns)
    assert exc_i5.value.invariant_id == "AMEP_I5"
    assert "3600 seconds" in exc_i5.value.detail


@pytest.mark.asyncio
async def test_trap_b_execution_deadline_and_parent_expiry_confinement(
    db_session: AsyncSession,
) -> None:
    """Trap B: Token expires_at never outlives min(parent_expiry, execution_deadline, +3600s)."""
    ws_id = await create_workspace(db_session, name="WS-TrapB")
    user_id = await create_user(db_session, ws_id, handle="@utrapb", display_name="User TrapB")
    agent_id = await create_agent(db_session, ws_id, display_name="agt-trapb")
    proj_id = await create_project(db_session, ws_id, identifier="TRPB", name="Trap B")

    # 1. Execution invocation with 300s deadline caps a 1800s mint request to <= deadline_at.
    exec_cap = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )
    short_deadline = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=300)
    await _seed_running_invocation(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        exec_id=exec_cap,
        agent_id=agent_id,
        deadline_at=short_deadline,
    )

    rec_capped, _tok_capped = await mint_ephemeral_token(
        db_session,
        workspace_id=ws_id,
        execution_id=exec_cap,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        ttl_seconds=1800,
    )
    assert rec_capped.expires_at <= short_deadline

    # 2. output_json fallback deadline_at when column is NULL also caps expiry.
    exec_out = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )
    json_deadline = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=240)
    await _seed_running_invocation(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        exec_id=exec_out,
        agent_id=agent_id,
        deadline_at=None,
        output_json={"deadline_at": json_deadline.isoformat()},
    )
    rec_json_cap, _ = await mint_ephemeral_token(
        db_session,
        workspace_id=ws_id,
        execution_id=exec_out,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        ttl_seconds=1800,
    )
    assert rec_json_cap.expires_at <= json_deadline

    # 3. Parent credential with shorter expires_at_mono_ns rejects wider TTL (403 AMEP_I5).
    now_ns = 10_000_000_000
    with pytest.raises(DelegationAttenuationError) as exc_dl:
        verify_ephemeral_delegation_chain(
            token_fingerprint=fingerprint_token_12("exceed-dl"),
            workspace_id=ws_id,
            execution_id=exec_cap,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            allowed_tools=["read_ticket"],
            max_calls=5,
            calls_used=0,
            expires_at=short_deadline + dt.timedelta(seconds=60),
            execution_deadline=short_deadline,
        )
    assert exc_dl.value.invariant_id == "AMEP_I5"

    short_parent = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fingerprint_token_12("short-parent"),
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
        remaining_calls=25,
        expires_at_mono_ns=now_ns + 60_000_000_000,
        depth=0,
        active=True,
    )
    with pytest.raises(ProblemException) as exc_parent:
        await mint_ephemeral_token(
            db_session,
            workspace_id=ws_id,
            execution_id=exec_cap,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            ttl_seconds=180,
            parent_step=short_parent,
        )
    assert exc_parent.value.status == 403
    assert exc_parent.value.code == "DELEGATION_ATTENUATION_VIOLATION"

    # 4. Already-expired execution deadline fails closed on mint.
    exec_exp = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )
    await _seed_running_invocation(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        exec_id=exec_exp,
        agent_id=agent_id,
        deadline_at=dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5),
    )
    with pytest.raises(ProblemException) as exc_expired_dl:
        await mint_ephemeral_token(
            db_session,
            workspace_id=ws_id,
            execution_id=exec_exp,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            ttl_seconds=120,
        )
    assert exc_expired_dl.value.status == 422
    assert exc_expired_dl.value.code == "INVALID_EXPIRATION"


@pytest.mark.asyncio
async def test_renew_ephemeral_token_lifecycle_and_internal_endpoint_guards(  # noqa: PLR0915
    db_session: AsyncSession,
) -> None:
    """Verify renew_ephemeral_token preserves calls_used, enforces AMEP_I6/I5, and guards HTTP."""
    ws_id = await create_workspace(db_session, name="WS-Renew")
    user_id = await create_user(db_session, ws_id, handle="@urenew", display_name="User Renew")
    agent_id = await create_agent(db_session, ws_id, display_name="agt-renew")
    proj_id = await create_project(db_session, ws_id, identifier="RENW", name="Renew Proj")
    exec_id = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
    )
    gate_deadline = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=1800)
    await _seed_running_invocation(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        exec_id=exec_id,
        agent_id=agent_id,
        deadline_at=gate_deadline,
    )

    rec, token = await mint_ephemeral_token(
        db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["read_ticket", "search_tickets"],
        ttl_seconds=120,
        max_calls=5,
    )
    initial_expires = rec.expires_at

    # Consume 2 calls before renewing
    c1 = await introspect_and_consume_ephemeral_token(
        db_session, token=token, surface="agent", consume_call=True, tool_name="read_ticket"
    )
    c2 = await introspect_and_consume_ephemeral_token(
        db_session, token=token, surface="agent", consume_call=True, tool_name="search_tickets"
    )
    assert c1.calls_used == 1
    assert c2.calls_used == 2

    # Invalid renewal inputs fail closed
    for bad_ttl in (0, -1, 3601, True, False):
        with pytest.raises(ProblemException) as exc_bad_ttl:
            await renew_ephemeral_token(db_session, token=token, ttl_seconds=bad_ttl)
        assert exc_bad_ttl.value.status == 422
        assert exc_bad_ttl.value.code == "INVALID_EXPIRATION"

    for bad_tok in ("", EPHEMERAL_TOKEN_PREFIX + "z" * 43):
        with pytest.raises(ProblemException) as exc_not_found:
            await renew_ephemeral_token(db_session, token=bad_tok, ttl_seconds=300)
        assert exc_not_found.value.status == 401
        assert exc_not_found.value.code == "TOKEN_EXPIRED_OR_REVOKED"

    # Renew via internal HTTP endpoint: unauth -> 401, mcp-gateway -> 403, agent-runtime -> 200
    await db_session.commit()
    app = create_app(Settings())
    app.state.session_factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    internal_app = create_internal_app(app)

    transport = httpx.ASGITransport(app=internal_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        renew_path = "/internal/v1/mcp/ephemeral-tokens/renew"
        renew_payload = {"token": token, "ttl_seconds": 3600}
        renew_body = json.dumps(renew_payload).encode("utf-8")

        res_unauth = await client.post(renew_path, json=renew_payload)
        assert res_unauth.status_code == 401

        gw_hdr = create_internal_service_auth_header(
            principal="mcp-gateway",
            method="POST",
            path=renew_path,
            body_bytes=renew_body,
        )
        res_gw = await client.post(
            renew_path,
            content=renew_body,
            headers={"Content-Type": "application/json", "X-KB-Internal-Auth": gw_hdr},
        )
        assert res_gw.status_code == 403
        assert res_gw.json()["code"] == "FORBIDDEN"

        agt_hdr = create_internal_service_auth_header(
            principal="agent-runtime",
            method="POST",
            path=renew_path,
            body_bytes=renew_body,
        )
        res_ok = await client.post(
            renew_path,
            content=renew_body,
            headers={"Content-Type": "application/json", "X-KB-Internal-Auth": agt_hdr},
        )
        assert res_ok.status_code == 200
        body = res_ok.json()
        renewed_exp = dt.datetime.fromisoformat(body["expires_at"])
        assert renewed_exp > initial_expires
        assert renewed_exp <= gate_deadline
        assert body["calls_used"] == 2
        assert body["max_calls"] == 5

        # Negative TTL through internal endpoint raises 422 INVALID_EXPIRATION (not Pydantic 422)
        over_body = json.dumps({"token": token, "ttl_seconds": 3601}).encode("utf-8")
        over_hdr = create_internal_service_auth_header(
            principal="kanban-api",
            method="POST",
            path="/internal/v1/mcp/ephemeral-tokens/renew",
            body_bytes=over_body,
        )
        res_over = await client.post(
            renew_path,
            content=over_body,
            headers={"Content-Type": "application/json", "X-KB-Internal-Auth": over_hdr},
        )
        assert res_over.status_code == 422
        assert res_over.json()["code"] == "INVALID_EXPIRATION"

    # Disabled principal fails closed (AMEP_I6 -> 401 DELEGATION_CHAIN_REVOKED)
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :p"),
        {"p": agent_id},
    )
    with pytest.raises(ProblemException) as exc_dis:
        await renew_ephemeral_token(db_session, token=token, ttl_seconds=300)
    assert exc_dis.value.status == 401
    assert exc_dis.value.code == "DELEGATION_CHAIN_REVOKED"

    await db_session.execute(
        text("UPDATE principals SET status = 'ACTIVE' WHERE id = :p"),
        {"p": agent_id},
    )

    # Unbound kanban_app session binds GUCs and renews cleanly, preserving calls_used
    async with db_session.begin_nested():
        await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
        await db_session.execute(
            text(
                "SELECT set_config('app.workspace_id', '', true), "
                "set_config('app.principal_id', '', true)"
            )
        )
        rec_rls = await renew_ephemeral_token(db_session, token=token, ttl_seconds=600)
        assert rec_rls.calls_used == 2
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))

    # Expired execution deadline rejects renewal fail-closed
    await db_session.execute(
        text(
            "UPDATE workflow_hook_invocations "
            "SET deadline_at = clock_timestamp() - interval '5 seconds' "
            "WHERE execution_id = :eid"
        ),
        {"eid": exec_id},
    )
    with pytest.raises(ProblemException) as exc_dl_exp:
        await renew_ephemeral_token(db_session, token=token, ttl_seconds=300)
    assert exc_dl_exp.value.status == 422
    assert exc_dl_exp.value.code == "INVALID_EXPIRATION"

    await db_session.execute(
        text("UPDATE workflow_hook_invocations SET deadline_at = :dl WHERE execution_id = :eid"),
        {"dl": gate_deadline, "eid": exec_id},
    )

    # Revoked token cannot be renewed
    assert await revoke_ephemeral_tokens_by_execution(db_session, execution_id=exec_id) == 1
    with pytest.raises(ProblemException) as exc_rev:
        await renew_ephemeral_token(db_session, token=token, ttl_seconds=300)
    assert exc_rev.value.status == 401
    assert exc_rev.value.code == "TOKEN_EXPIRED_OR_REVOKED"
