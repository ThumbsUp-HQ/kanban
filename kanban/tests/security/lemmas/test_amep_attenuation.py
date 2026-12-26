# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913
"""Tests for AMEP I1..I6 multi-hop delegation attenuation and live MCP key wiring."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.rls.context import RLSContext, bind_rls_context
from kanban.api.problems import ProblemException
from kanban.security.ephemeral_mcp_tokens import (
    introspect_and_consume_ephemeral_token,
    mint_ephemeral_token,
    verify_ephemeral_delegation_chain,
)
from kanban.security.lemmas.attenuation import (
    ALLOWED_EPHEMERAL_TOOLS,
    MAX_EPHEMERAL_TTL_NS,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import Capability
from kanban.security.mcp_keys import (
    _verify_introspection_attenuation,
    introspect_subject_token,
    mint_mcp_api_key,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_agent,
    create_project,
    create_user,
    create_workspace,
)
from kanban.tests.security.test_internal_route_isolation import seed_bound_execution

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _syn_tok(*parts: str) -> str:
    """Build synthetic token fixtures dynamically to avoid raw secret-pattern literals."""
    return "_".join(parts)


def _build_4_hop_chain(
    *,
    now_ns: int = 10_000_000_000,
    ws_id: uuid.UUID | None = None,
    proj1: uuid.UUID | None = None,
    proj2: uuid.UUID | None = None,
    pid: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
) -> tuple[DelegationStep, ...]:
    ws = ws_id or uuid.uuid4()
    p1 = proj1 or uuid.uuid4()
    p2 = proj2 or uuid.uuid4()
    user = pid or uuid.uuid4()
    agent = agent_id or uuid.uuid4()
    fp1 = fingerprint_token_12(_syn_tok("kb", "agt", "example", "parent", "key", "material", "1"))
    fp2 = fingerprint_token_12(
        _syn_tok("kb", "agt", "eph", "example", "leaf", "token", "material", "2")
    )
    return (
        DelegationStep(
            step_kind="session",
            credential_id=uuid.uuid4(),
            token_fingerprint_12=None,
            principal_id=user,
            agent_principal_id=None,
            workspace_allowlist=frozenset({ws}),
            project_allowlist=None,
            capability_mask=int(Capability.ALL),
            allowed_tools=None,
            remaining_calls=None,
            expires_at_mono_ns=now_ns + 3_600_000_000_000,
            depth=0,
            max_depth=4,
            active=True,
            surface=None,
        ),
        DelegationStep(
            step_kind="mcp_api_key",
            credential_id=uuid.uuid4(),
            token_fingerprint_12=fp1,
            principal_id=user,
            agent_principal_id=agent,
            workspace_allowlist=frozenset({ws}),
            project_allowlist=frozenset({p1, p2}),
            capability_mask=0x1F,
            allowed_tools=frozenset({"search_tickets", "read_ticket", "create_ticket"}),
            remaining_calls=None,
            expires_at_mono_ns=now_ns + 1_800_000_000_000,
            depth=1,
            max_depth=4,
            active=True,
            surface="agent",
        ),
        DelegationStep(
            step_kind="connection_scope",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=user,
            agent_principal_id=agent,
            workspace_allowlist=frozenset({ws}),
            project_allowlist=frozenset({p1}),
            capability_mask=0x1F,
            allowed_tools=frozenset({"search_tickets", "read_ticket"}),
            remaining_calls=25,
            expires_at_mono_ns=now_ns + 600_000_000_000,
            depth=2,
            max_depth=4,
            active=True,
            surface="agent",
        ),
        DelegationStep(
            step_kind="ephemeral_token",
            credential_id=uuid.uuid4(),
            token_fingerprint_12=fp2,
            principal_id=user,
            agent_principal_id=agent,
            workspace_allowlist=frozenset({ws}),
            project_allowlist=frozenset({p1}),
            capability_mask=int(Capability.VIEW),
            allowed_tools=frozenset({"search_tickets", "read_ticket"}),
            remaining_calls=10,
            issued_at_mono_ns=now_ns,
            expires_at_mono_ns=now_ns + 60_000_000_000,
            depth=3,
            max_depth=4,
            active=True,
            surface="agent",
        ),
    )


def test_4_hop_single_step_and_fingerprint_hygiene() -> None:
    """Valid 4-hop, 1-step, and docs-alias chains succeed; raw tokens rejected without echo."""
    now_ns = 10_000_000_000
    chain = _build_4_hop_chain(now_ns=now_ns)
    w = verify_attenuation_chain(chain, now_mono_ns=now_ns)
    w.assert_bound(
        principal_id=chain[-1].principal_id,
        agent_principal_id=chain[-1].agent_principal_id,
        workspace_id=next(iter(chain[-1].workspace_allowlist or ())),
        required_mask=int(Capability.VIEW),
        now_mono_ns=now_ns + 1_000,
    )

    # Verify domain separation decouples token_fingerprint_12 from raw SHA-256 DB digest prefix.
    probe_tok = _syn_tok("kb", "agt", "domain", "sep", "probe", "value")
    fp_probe = fingerprint_token_12(probe_tok)
    assert (
        fp_probe
        == hashlib.sha256(b"kb-amep-token-fp/v1\x00" + probe_tok.encode("utf-8")).hexdigest()[:12]
    )
    assert fp_probe != hashlib.sha256(probe_tok.encode("utf-8")).hexdigest()[:12]

    # Single-step root chain and max depth=4 (5 hops: 0..4).
    w_root = verify_attenuation_chain((chain[0],), now_mono_ns=now_ns)
    assert w_root.principal_id == chain[0].principal_id
    hop4 = DelegationStep(
        step_kind="tool_call",
        credential_id=None,
        token_fingerprint_12=chain[-1].token_fingerprint_12,
        principal_id=chain[-1].principal_id,
        agent_principal_id=chain[-1].agent_principal_id,
        workspace_allowlist=chain[-1].workspace_allowlist,
        project_allowlist=chain[-1].project_allowlist,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=9,
        expires_at_mono_ns=chain[-1].expires_at_mono_ns,
        depth=4,
        max_depth=4,
        active=True,
        surface="agent",
    )
    verify_attenuation_chain((*chain, hop4), now_mono_ns=now_ns)

    # Docs surface 'search' alias normalizes onto 'search_knowledge'.
    pid = uuid.uuid4()
    docs_parent = DelegationStep(
        step_kind="oauth_grant",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"search_knowledge", "read_doc"}),
        depth=0,
        max_depth=2,
        surface="docs",
    )
    docs_child = DelegationStep(
        step_kind="ephemeral_token",
        credential_id=None,
        token_fingerprint_12=fingerprint_token_12(b"docs-bytes-tok"),
        principal_id=pid,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"search"}),
        remaining_calls=5,
        issued_at_mono_ns=now_ns,
        expires_at_mono_ns=now_ns + 60_000_000_000,
        depth=1,
        max_depth=2,
        surface="docs",
    )
    verify_attenuation_chain((docs_parent, docs_child), now_mono_ns=now_ns)

    # Root step with surface=None normalizes alias tools symmetrically against child surface.
    unsurfaced_parent = DelegationStep(
        step_kind="oauth_grant",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"search"}),
        depth=0,
        max_depth=2,
        surface=None,
    )
    docs_alias_child = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=None,
        token_fingerprint_12=fingerprint_token_12(b"docs-alias-child"),
        principal_id=pid,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"search_knowledge"}),
        depth=1,
        max_depth=2,
        surface="docs",
    )
    verify_attenuation_chain((unsurfaced_parent, docs_alias_child), now_mono_ns=now_ns)

    # Reject raw bearer tokens without echoing them in error message.
    raw_secret = _syn_tok("kb", "agt", "SECRETTOKEN", "NEVER", "ECHO", "1234567890")
    with pytest.raises(ValueError, match="12 lowercase hex") as exc_fp:
        DelegationStep(
            step_kind="mcp_api_key",
            credential_id=None,
            token_fingerprint_12=raw_secret,
            principal_id=pid,
        )
    assert raw_secret not in str(exc_fp.value)

    # Reject str/bytes containers and boolean numeric fields.
    with pytest.raises(TypeError, match="frozenset"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            allowed_tools="read_ticket",  # type: ignore[arg-type]
        )
    with pytest.raises(TypeError, match="capability_mask"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            capability_mask=True,
        )
    with pytest.raises(TypeError, match="remaining_calls"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            remaining_calls=False,
        )


def test_amep_i1_to_i6_negative_invariants() -> None:
    """Every AMEP invariant I1..I6 rejects widening, malformed inputs, or revocation."""
    now_ns = 10_000_000_000
    s0, s1, s2, s3 = _build_4_hop_chain(now_ns=now_ns)
    ws_other = uuid.uuid4()
    proj_other = uuid.uuid4()

    # Empty chain & invalid now_mono_ns.
    with pytest.raises(DelegationAttenuationError) as exc_empty:
        verify_attenuation_chain((), now_mono_ns=now_ns)
    assert exc_empty.value.invariant_id == "AMEP_I1"

    with pytest.raises(DelegationAttenuationError) as exc_now:
        verify_attenuation_chain((s0,), now_mono_ns=True)
    assert exc_now.value.invariant_id == "AMEP_I5"

    def _mod(step: DelegationStep, **updates: object) -> DelegationStep:
        return DelegationStep(**{**{k: getattr(step, k) for k in step.__slots__}, **updates})

    # AMEP_I1: root depth != 0, max_depth > 4, jump depth, child max_depth widening.
    i1_cases: list[tuple[DelegationStep, ...]] = [
        (_mod(s0, depth=1),),
        (_mod(s0, max_depth=5),),
        (s0, _mod(s1, depth=2)),
        (_mod(s0, max_depth=1), s1, s2),
        (s0, _mod(s1, max_depth=1), _mod(s2, max_depth=1)),
    ]
    for bad_chain in i1_cases:
        with pytest.raises(DelegationAttenuationError) as exc_i1:
            verify_attenuation_chain(bad_chain, now_mono_ns=now_ns)
        assert exc_i1.value.invariant_id == "AMEP_I1"

    # AMEP_I2: principal switch, surface switch, workspace/project None/empty/superset widening.
    i2_cases: list[tuple[DelegationStep, ...]] = [
        (s0, _mod(s1, principal_id=uuid.uuid4())),
        (s0, s1, _mod(s2, agent_principal_id=uuid.uuid4())),
        (s0, s1, _mod(s2, surface="docs")),
        (s0, _mod(s1, workspace_allowlist=None)),
        (s0, _mod(s1, workspace_allowlist=frozenset({ws_other}))),
        (s0, s1, _mod(s2, project_allowlist=None)),
        (s0, s1, _mod(s2, project_allowlist=frozenset({proj_other}))),
        (
            s0,
            _mod(s1, project_allowlist=frozenset()),
            _mod(s2, project_allowlist=frozenset({proj_other})),
        ),
    ]
    for bad_chain in i2_cases:
        with pytest.raises(DelegationAttenuationError) as exc_i2:
            verify_attenuation_chain(bad_chain, now_mono_ns=now_ns)
        assert exc_i2.value.invariant_id == "AMEP_I2"

    # AMEP_I3: out-of-range mask, mask widening, non-VIEW ephemeral token.
    i3_cases: list[tuple[DelegationStep, ...]] = [
        (_mod(s0, capability_mask=256),),
        (s0, s1, _mod(s2, capability_mask=0xFF)),
        (s0, s1, s2, _mod(s3, capability_mask=int(Capability.VIEW | Capability.COMMENT))),
    ]
    for bad_chain in i3_cases:
        with pytest.raises(DelegationAttenuationError) as exc_i3:
            verify_attenuation_chain(bad_chain, now_mono_ns=now_ns)
        assert exc_i3.value.invariant_id == "AMEP_I3"

    # AMEP_I4: tool universe widening, superset, ephemeral forbidden tool / empty / >4.
    i4_cases: list[tuple[DelegationStep, ...]] = [
        (s0, s1, _mod(s2, allowed_tools=None)),
        (s0, s1, _mod(s2, allowed_tools=frozenset({"delete_ticket"}))),
        (
            s0,
            _mod(s1, allowed_tools=frozenset({"create_ticket"})),
            _mod(s2, allowed_tools=frozenset({"create_ticket"})),
            _mod(s3, allowed_tools=frozenset({"create_ticket"})),
        ),
        (s0, s1, s2, _mod(s3, allowed_tools=frozenset())),
    ]
    for bad_chain in i4_cases:
        with pytest.raises(DelegationAttenuationError) as exc_i4:
            verify_attenuation_chain(bad_chain, now_mono_ns=now_ns)
        assert exc_i4.value.invariant_id == "AMEP_I4"

    # AMEP_I5: expired step, negative calls, TTL/call widening, ephemeral >25 calls / >120s.
    assert s1.expires_at_mono_ns is not None
    i5_cases: list[tuple[DelegationStep, ...]] = [
        (_mod(s0, expires_at_mono_ns=now_ns),),
        (s0, s1, _mod(s2, remaining_calls=-1)),
        (s0, s1, _mod(s2, expires_at_mono_ns=None)),
        (s0, s1, _mod(s2, expires_at_mono_ns=s1.expires_at_mono_ns + 1)),
        (s0, _mod(s1, remaining_calls=10), _mod(s2, remaining_calls=15)),
        (s0, s1, s2, _mod(s3, remaining_calls=None)),
        (s0, s1, s2, _mod(s3, remaining_calls=26)),
        (s0, s1, s2, _mod(s3, expires_at_mono_ns=now_ns + MAX_EPHEMERAL_TTL_NS + 1)),
        (
            _mod(s0, expires_at_mono_ns=None, remaining_calls=None),
            _mod(
                s3,
                depth=1,
                issued_at_mono_ns=None,
                expires_at_mono_ns=now_ns + MAX_EPHEMERAL_TTL_NS + 1,
            ),
        ),
        (
            _mod(s0, expires_at_mono_ns=None, remaining_calls=None),
            _mod(s3, depth=1, expires_at_mono_ns=None),
        ),
        (
            _mod(s0, expires_at_mono_ns=None, remaining_calls=None),
            _mod(s3, depth=1, remaining_calls=None),
        ),
        (
            _mod(s0, expires_at_mono_ns=None, remaining_calls=None),
            _mod(
                s3,
                depth=1,
                issued_at_mono_ns=now_ns + 100_000_000_000,
                expires_at_mono_ns=now_ns + MAX_EPHEMERAL_TTL_NS + 1,
            ),
        ),
    ]
    for bad_chain in i5_cases:
        with pytest.raises(DelegationAttenuationError) as exc_i5:
            verify_attenuation_chain(bad_chain, now_mono_ns=now_ns)
        assert exc_i5.value.invariant_id == "AMEP_I5"

    # AMEP_I6: root or intermediate revocation immediately fails closed.
    for inactive_idx in range(4):
        mutated = [s0, s1, s2, s3]
        mutated[inactive_idx] = _mod(mutated[inactive_idx], active=False)
        with pytest.raises(DelegationRevokedError) as exc_i6:
            verify_attenuation_chain(mutated, now_mono_ns=now_ns)
        assert exc_i6.value.invariant_id == "AMEP_I6"
        assert exc_i6.value.step_index == inactive_idx


@pytest.mark.asyncio
async def test_live_ephemeral_and_mcp_key_attenuation_wiring(
    db_session: AsyncSession,
) -> None:
    """Exercise mint/introspect/consume ephemeral tokens and mcp_keys AMEP wiring."""
    ws_id = await create_workspace(db_session, name="AMEP Live WS")
    user_id = await create_user(db_session, ws_id, handle="@amep_u", display_name="AMEP User")
    agent_id = await create_agent(db_session, ws_id, display_name="AMEP Agent")
    proj_id = await create_project(db_session, ws_id, identifier="AMEP", created_by_id=user_id)
    await add_role_binding(
        db_session, ws_id, user_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_id, user_id, role="PROJECT_ADMIN", scope_type="project", project_id=proj_id
    )
    exec_id = await seed_bound_execution(
        db_session,
        ws_id=ws_id,
        proj_id=proj_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        status="running_sync",
    )

    # Negative parent_step tests on mint_ephemeral_token (401 revoked, 403 widening).
    revoked_parent = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fingerprint_token_12("revoked-parent"),
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
        remaining_calls=25,
        depth=0,
        active=False,
    )
    with pytest.raises(ProblemException) as exc_401:
        await mint_ephemeral_token(
            db_session,
            workspace_id=ws_id,
            execution_id=exec_id,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            allowed_tools=["read_ticket"],
            parent_step=revoked_parent,
        )
    assert exc_401.value.status == 401
    assert exc_401.value.code == "DELEGATION_CHAIN_REVOKED"

    narrow_parent = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fingerprint_token_12("narrow-parent"),
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=5,
        depth=0,
        active=True,
    )
    with pytest.raises(ProblemException) as exc_403:
        await mint_ephemeral_token(
            db_session,
            workspace_id=ws_id,
            execution_id=exec_id,
            invoking_principal_id=user_id,
            agent_principal_id=agent_id,
            project_id=proj_id,
            allowed_tools=["read_ticket", "search_tickets"],
            max_calls=5,
            parent_step=narrow_parent,
        )
    assert exc_403.value.status == 403
    assert exc_403.value.code == "DELEGATION_ATTENUATION_VIOLATION"

    # Positive mint, non-consume introspect, and consume call.
    _rec, eph_tok = await mint_ephemeral_token(
        db_session,
        workspace_id=ws_id,
        execution_id=exec_id,
        invoking_principal_id=user_id,
        agent_principal_id=agent_id,
        project_id=proj_id,
        allowed_tools=["read_ticket", "search_tickets"],
        max_calls=5,
        ttl_seconds=60,
    )
    res_nc = await introspect_and_consume_ephemeral_token(
        db_session, token=eph_tok, surface="agent", consume_call=False
    )
    assert res_nc.active is True
    res_c = await introspect_and_consume_ephemeral_token(
        db_session, token=eph_tok, surface="agent", consume_call=True, tool_name="read_ticket"
    )
    assert res_c.active is True

    # Parent revocation helper raises DelegationRevokedError (AMEP_I6) both with and
    # without an explicit active parent_step.
    active_parent = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fingerprint_token_12("active-parent"),
        principal_id=user_id,
        agent_principal_id=agent_id,
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
        remaining_calls=25,
        depth=0,
        active=True,
    )
    for opt_parent in (None, active_parent):
        with pytest.raises(DelegationRevokedError):
            verify_ephemeral_delegation_chain(
                token_fingerprint=fingerprint_token_12(eph_tok),
                workspace_id=ws_id,
                execution_id=exec_id,
                invoking_principal_id=user_id,
                agent_principal_id=agent_id,
                project_id=proj_id,
                allowed_tools=["read_ticket"],
                max_calls=5,
                calls_used=1,
                expires_at=datetime.now(UTC) + timedelta(seconds=60),
                parent_step=opt_parent,
                parent_active=False,
            )

    # Deactivating root user principal immediately fails child non-consume and consume
    # without burning calls_used in Postgres.
    calls_before = (
        await db_session.execute(
            text("SELECT calls_used FROM mcp_ephemeral_tokens WHERE execution_id = :eid"),
            {"eid": exec_id},
        )
    ).scalar_one()
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"), {"id": user_id}
    )
    res_dead_nc = await introspect_and_consume_ephemeral_token(
        db_session, token=eph_tok, surface="agent", consume_call=False
    )
    assert res_dead_nc.active is False
    assert res_dead_nc.reason == "TOKEN_EXPIRED_OR_REVOKED"
    res_dead = await introspect_and_consume_ephemeral_token(
        db_session, token=eph_tok, surface="agent", consume_call=True, tool_name="read_ticket"
    )
    assert res_dead.active is False
    assert res_dead.reason == "TOKEN_EXPIRED_OR_REVOKED"
    calls_after = (
        await db_session.execute(
            text("SELECT calls_used FROM mcp_ephemeral_tokens WHERE execution_id = :eid"),
            {"eid": exec_id},
        )
    ).scalar_one()
    assert calls_after == calls_before

    # Re-enable user and verify mcp_keys introspect_subject_token + invalid mask guard.
    await db_session.execute(
        text("UPDATE principals SET status = 'ACTIVE' WHERE id = :id"), {"id": user_id}
    )
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=user_id, workspace_id=ws_id, aal_level=2),
    )
    _key, raw_key = await mint_mcp_api_key(
        db_session,
        workspace_id=ws_id,
        principal_id=user_id,
        surface="agent",
        scopes=["agent:write"],
        created_by_id=user_id,
        capability_mask=159,
        caller_aal_level=2,
    )
    key_res = await introspect_subject_token(db_session, raw_key, surface="agent")
    assert key_res.active is True
    assert key_res.capability_mask == 159
    assert not _verify_introspection_attenuation(
        token=raw_key,
        credential_id=key_res.key_id,
        principal_id=user_id,
        step_kind="mcp_api_key",
        surface="agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=None,
        capability_mask=999,
    )
