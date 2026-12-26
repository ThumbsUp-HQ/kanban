# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913, PLR0915
"""Tests for GDP LemmaWitness[L], rls_tx_epoch TOCTOU guard, and FastAPI witness guards."""

from __future__ import annotations

import copy
import dataclasses
import gc
import pickle
import statistics
import time
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import literal, select, text

from database.rls.context import (
    RLSContext,
    UnboundRLSSessionError,
    bind_rls_context,
    bind_rls_context_sync,
    next_rls_tx_epoch,
)
from database.session import RLSSessionFactory
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import (
    DEFAULT_PROBLEM_HELP,
    ProblemException,
    problem_exception_handler,
    resolve_problem_help,
)
from kanban.api.request_id import _REQUEST_ID_CTX
from kanban.auth.mfa.policy import assert_admin_routes_protected, require_admin_aal2
from kanban.security.boundary import CredentialBoundary
from kanban.security.lemmas.guards import (
    _extract_target_object_id,
    _format_missing_capability_detail,
    _resolve_witness_request_id,
    combine_witnesses,
    require_admin_aal2_tx_witness,
    require_admin_aal2_witness,
    require_capability_witness,
)
from kanban.security.lemmas.primitives import Capability
from kanban.security.lemmas.witness import (
    _MINT_CAPABILITY,
    MAX_WITNESS_TTL_NS,
    AdminAal2Proven,
    AttenuatedDelegationProven,
    EditProven,
    LemmaWitness,
    ViewProven,
    WitnessBindingError,
    WitnessForgeryError,
    _mint_witness,
)
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


class _FakeSession:
    """Minimal SupportsSessionInfo test double with optional in_transaction()."""

    def __init__(self, info: dict[str, object], *, in_tx: bool = True) -> None:
        self._info = info
        self._in_tx = in_tx

    @property
    def info(self) -> dict[str, object]:
        return self._info

    def in_transaction(self) -> bool:
        return self._in_tx


class _InfoOnlySession:
    """Minimal SupportsSessionInfo exposing only .info."""

    def __init__(self, info: dict[str, object]) -> None:
        self._info = info

    @property
    def info(self) -> dict[str, object]:
        return self._info


def _make_edit_witness(
    *,
    principal_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
    capability_mask: int = int(Capability.VIEW | Capability.EDIT),
    fencing_token: int | None = 7,
    rls_tx_epoch: int | str | None = 42,
    request_id: str = "req-12345678",
    issued_at_mono_ns: int = 1_000_000_000,
    ttl_ns: int = MAX_WITNESS_TTL_NS,
    agent_principal_id: uuid.UUID | None = None,
) -> LemmaWitness[EditProven]:
    return _mint_witness(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        principal_id=principal_id or uuid.uuid4(),
        workspace_id=workspace_id or uuid.uuid4(),
        object_id=object_id or uuid.uuid4(),
        capability_mask=capability_mask,
        fencing_token=fencing_token,
        rls_tx_epoch=rls_tx_epoch,
        request_id=request_id,
        issued_at_mono_ns=issued_at_mono_ns,
        ttl_ns=ttl_ns,
        agent_principal_id=agent_principal_id,
    )


def test_mint_assert_bound_and_all_fields() -> None:
    """Valid witness passes assert_bound across all bound fields at the exact TTL edge."""
    pid = uuid.uuid4()
    aid = uuid.uuid4()
    ws_id = uuid.uuid4()
    oid = uuid.uuid4()
    sess = _FakeSession({"rls_tx_epoch": 99})
    w = _make_edit_witness(
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_id,
        object_id=oid,
        rls_tx_epoch=99,
        issued_at_mono_ns=10_000,
        ttl_ns=5_000,
    )
    w.assert_bound(
        principal_id=pid,
        agent_principal_id=aid,
        require_agent_match=True,
        workspace_id=ws_id,
        object_id=oid,
        required_mask=int(Capability.VIEW | Capability.EDIT),
        expected_fencing_token=7,
        session=sess,
        request_id="req-12345678",
        now_mono_ns=15_000,
    )
    # Info-only session lacking callable in_transaction() fails closed under KAN-913.
    bad_info_sess: Any = _InfoOnlySession({"rls_tx_epoch": 99})
    with pytest.raises(WitnessBindingError, match="in_transaction"):
        w.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            session=bad_info_sess,
            now_mono_ns=10_000,
        )
    # String rls_tx_epoch seals and verifies symmetrically.
    w_str = _make_edit_witness(
        principal_id=pid,
        rls_tx_epoch="epoch-str-1",
        issued_at_mono_ns=10_000,
        ttl_ns=5_000,
    )
    w_str.assert_bound(
        principal_id=pid,
        session=_FakeSession({"rls_tx_epoch": "epoch-str-1"}),
        now_mono_ns=10_000,
    )
    # Optional fencing_token=None encodes cleanly.
    w_nf = _make_edit_witness(principal_id=pid, fencing_token=None, issued_at_mono_ns=10_000)
    w_nf.assert_bound(principal_id=pid, now_mono_ns=10_000)
    # Optional object_id=None and workspace_id=None seal cleanly.
    w_amb: LemmaWitness[AdminAal2Proven] = _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=pid,
        workspace_id=None,
        object_id=None,
        capability_mask=int(Capability.ALL),
        rls_tx_epoch=None,
        request_id="req-amb",
        issued_at_mono_ns=10_000,
    )
    w_amb.assert_bound(principal_id=pid, now_mono_ns=10_000)


def test_witness_forgery_vectors_and_no_sentinel_leak() -> None:
    """Block every construction, copy, replace, pickle, subclass, and slot-tamper vector."""
    pid = uuid.uuid4()
    w = _make_edit_witness(principal_id=pid)

    with pytest.raises(WitnessForgeryError):
        LemmaWitness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            spec_sha256="0" * 64,
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            fencing_token=None,
            rls_tx_epoch=None,
            request_id="r",
            issued_at_mono_ns=1,
            ttl_ns=10,
        )
    with pytest.raises(WitnessForgeryError):
        LemmaWitness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            spec_sha256="0" * 64,
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            fencing_token=None,
            rls_tx_epoch=None,
            request_id="r",
            issued_at_mono_ns=1,
            ttl_ns=10,
            mint_guard=object(),
        )
    with pytest.raises(WitnessForgeryError):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r",
            ttl_ns=0,
        )
    with pytest.raises(WitnessForgeryError):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=256,
            request_id="r",
        )
    with pytest.raises(WitnessForgeryError):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r",
            issued_at_mono_ns=True,
        )
    with pytest.raises(WitnessForgeryError):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r",
            rls_tx_epoch=True,
        )
    with pytest.raises(WitnessForgeryError, match="unknown lemma_id"):
        _mint_witness(
            lemma_id="UNKNOWN_LEMMA_ID",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r",
        )
    with pytest.raises(WitnessForgeryError, match="fencing_token"):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            fencing_token=True,
            request_id="r",
        )
    with pytest.raises(WitnessForgeryError, match="fencing_token"):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            fencing_token="1",  # type: ignore[arg-type]  # noqa: S106
            request_id="r",
        )
    with pytest.raises(WitnessForgeryError, match="fencing_token"):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            fencing_token=-1,
            request_id="r",
        )
    with pytest.raises(WitnessForgeryError, match="rls_tx_epoch"):
        _mint_witness(
            lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            rls_tx_epoch=object(),  # type: ignore[arg-type]
            request_id="r",
        )

    # Copy, deepcopy, replace, pickle, reduce, getstate, subclassing all fail closed.
    with pytest.raises(WitnessForgeryError):
        copy.copy(w)
    with pytest.raises(WitnessForgeryError):
        copy.deepcopy(w)
    with pytest.raises(WitnessForgeryError):
        dataclasses.replace(w, capability_mask=0xFF)
    with pytest.raises(WitnessForgeryError):
        w.__replace__(capability_mask=0xFF)
    with pytest.raises(WitnessForgeryError):
        pickle.dumps(w)
    with pytest.raises(WitnessForgeryError):
        w.__reduce__()
    with pytest.raises(WitnessForgeryError):
        w.__reduce_ex__(4)
    with pytest.raises(WitnessForgeryError):
        w.__getstate__()
    with pytest.raises(WitnessForgeryError):
        type("EvilWitness", (LemmaWitness,), {})

    # Uninitialized object.__new__ and slot-descriptor tampering defeated by BLAKE2b seal.
    uninit = object.__new__(LemmaWitness)
    with pytest.raises(WitnessForgeryError):
        uninit.assert_bound(principal_id=pid)

    tampered = _make_edit_witness(principal_id=pid, capability_mask=int(Capability.VIEW))
    object.__setattr__(tampered, "capability_mask", int(Capability.ALL))
    with pytest.raises(WitnessForgeryError):
        tampered.assert_bound(principal_id=pid)

    # Sentinel never lives on any slot or referent.
    assert not hasattr(w, "__dict__")
    for slot in w.__slots__:
        assert getattr(w, slot) is not _MINT_CAPABILITY
    assert all(ref is not _MINT_CAPABILITY for ref in gc.get_referents(w))
    assert "mint_guard" not in repr(w)


def test_witness_binding_mismatches_and_combine() -> None:
    """Cover every assert_bound failure branch and combine_witnesses rules."""
    pid = uuid.uuid4()
    other = uuid.uuid4()
    ws_id = uuid.uuid4()
    oid = uuid.uuid4()
    w = _make_edit_witness(
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        capability_mask=int(Capability.VIEW | Capability.EDIT),
        fencing_token=7,
        rls_tx_epoch=12,
        request_id="req-aaaa",
        issued_at_mono_ns=1_000,
        ttl_ns=500,
    )

    # Bad now_mono_ns, clock regression, expired TTL.
    with pytest.raises(WitnessBindingError, match="now_mono_ns"):
        w.assert_bound(principal_id=pid, now_mono_ns=True)
    with pytest.raises(WitnessBindingError, match="regression"):
        w.assert_bound(principal_id=pid, now_mono_ns=999)
    with pytest.raises(WitnessBindingError, match="expired"):
        w.assert_bound(principal_id=pid, now_mono_ns=1_501)

    # Identity, agent, workspace, object, mask, fencing, request mismatches.
    with pytest.raises(WitnessBindingError, match="principal_id"):
        w.assert_bound(principal_id=other, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="agent_principal_id"):
        w.assert_bound(principal_id=pid, agent_principal_id=other, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="workspace_id"):
        w.assert_bound(principal_id=pid, workspace_id=other, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="object_id"):
        w.assert_bound(principal_id=pid, object_id=other, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="required_mask"):
        w.assert_bound(principal_id=pid, required_mask=True, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="capability_mask"):
        w.assert_bound(principal_id=pid, required_mask=int(Capability.DELETE), now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="fencing_token"):
        w.assert_bound(principal_id=pid, expected_fencing_token=8, now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="request_id"):
        w.assert_bound(principal_id=pid, request_id="req-bbbb", now_mono_ns=1_100)

    # Session epoch checks.
    w_no_epoch = _make_edit_witness(principal_id=pid, rls_tx_epoch=None, issued_at_mono_ns=1_000)
    with pytest.raises(WitnessBindingError, match="not bound"):
        w_no_epoch.assert_bound(
            principal_id=pid, session=_FakeSession({"rls_tx_epoch": 12}), now_mono_ns=1_100
        )
    with pytest.raises(WitnessBindingError, match="no active transaction"):
        w.assert_bound(
            principal_id=pid,
            session=_FakeSession({"rls_tx_epoch": 12}, in_tx=False),
            now_mono_ns=1_100,
        )
    with pytest.raises(WitnessBindingError, match="missing active"):
        w.assert_bound(principal_id=pid, session=_FakeSession({}), now_mono_ns=1_100)
    with pytest.raises(WitnessBindingError, match="does not match"):
        w.assert_bound(
            principal_id=pid, session=_FakeSession({"rls_tx_epoch": 13}), now_mono_ns=1_100
        )
    with pytest.raises(WitnessBindingError, match="does not match"):
        w.assert_bound(
            principal_id=pid, session=_FakeSession({"rls_tx_epoch": "12"}), now_mono_ns=1_100
        )

    # Combine same-object witnesses (OR mask + min expiry) and ambient+object (keeps object mask).
    w_view: LemmaWitness[ViewProven] = _mint_witness(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        capability_mask=int(Capability.VIEW),
        fencing_token=7,
        rls_tx_epoch=12,
        request_id="req-aaaa",
        issued_at_mono_ns=1_100,
        ttl_ns=200,
    )
    conj = combine_witnesses(w, w_view, now_mono_ns=1_150)
    assert conj.issued_at_mono_ns == 1_100
    assert conj.ttl_ns == 200
    assert conj.capability_mask == int(Capability.VIEW | Capability.EDIT)
    conj.assert_bound(principal_id=pid, object_id=oid, now_mono_ns=1_200)

    w_adm: LemmaWitness[AdminAal2Proven] = _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=pid,
        workspace_id=ws_id,
        object_id=None,
        capability_mask=int(Capability.ALL),
        fencing_token=None,
        rls_tx_epoch=None,
        request_id="req-aaaa",
        issued_at_mono_ns=1_050,
        ttl_ns=400,
    )
    conj_amb = combine_witnesses(w_adm, w, now_mono_ns=1_150)
    assert conj_amb.object_id is None
    assert conj_amb.capability_mask == int(Capability.VIEW | Capability.EDIT)
    assert conj_amb.rls_tx_epoch is None
    assert conj_amb.fencing_token is None

    conj_amb2 = combine_witnesses(w, w_adm, now_mono_ns=1_150)
    assert conj_amb2.capability_mask == int(Capability.VIEW | Capability.EDIT)

    # Ambient attenuation ceiling MUST intersect (never union-widen) on ambient+ambient
    # and ambient+object compositions (BLOCKING-1 regression), without promoting None.
    w_del: LemmaWitness[AttenuatedDelegationProven] = _mint_witness(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        principal_id=pid,
        workspace_id=ws_id,
        object_id=None,
        capability_mask=int(Capability.VIEW),
        fencing_token=None,
        rls_tx_epoch=None,
        request_id="req-aaaa",
        issued_at_mono_ns=1_050,
        ttl_ns=400,
    )
    conj_amb_amb = combine_witnesses(w_adm, w_del, now_mono_ns=1_150)
    assert conj_amb_amb.object_id is None
    assert conj_amb_amb.capability_mask == int(Capability.VIEW)

    conj_amb_obj = combine_witnesses(w_del, w, now_mono_ns=1_150)
    assert conj_amb_obj.object_id is None
    assert conj_amb_obj.capability_mask == int(Capability.VIEW)
    with pytest.raises(WitnessBindingError, match="capability"):
        conj_amb_obj.assert_bound(
            principal_id=pid,
            required_mask=int(Capability.EDIT),
            now_mono_ns=1_150,
        )

    # Combine rejections.
    with pytest.raises(WitnessBindingError, match="principal_id"):
        combine_witnesses(
            w,
            _make_edit_witness(principal_id=other, issued_at_mono_ns=1_000),
            now_mono_ns=1_100,
        )
    with pytest.raises(WitnessBindingError, match="agent_principal_id"):
        combine_witnesses(
            w,
            _make_edit_witness(
                principal_id=pid,
                agent_principal_id=other,
                request_id="req-aaaa",
                issued_at_mono_ns=1_000,
            ),
            now_mono_ns=1_100,
        )
    with pytest.raises(WitnessBindingError, match="request_id"):
        combine_witnesses(
            w,
            _make_edit_witness(principal_id=pid, request_id="req-diff", issued_at_mono_ns=1_000),
            now_mono_ns=1_100,
        )
    with pytest.raises(WitnessBindingError, match="conflicting object_id"):
        combine_witnesses(
            w,
            _make_edit_witness(
                principal_id=pid,
                workspace_id=ws_id,
                object_id=other,
                request_id="req-aaaa",
                issued_at_mono_ns=1_000,
            ),
            now_mono_ns=1_100,
        )
    w_disjoint = _make_edit_witness(
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        fencing_token=7,
        rls_tx_epoch=12,
        request_id="req-aaaa",
        issued_at_mono_ns=1_400,
        ttl_ns=200,
    )
    w_short = _make_edit_witness(
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        fencing_token=7,
        rls_tx_epoch=12,
        request_id="req-aaaa",
        issued_at_mono_ns=1_000,
        ttl_ns=200,
    )
    with pytest.raises(WitnessBindingError, match="expired"):
        combine_witnesses(w_short, w_disjoint, now_mono_ns=1_450)
    w_late_only = _make_edit_witness(
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        fencing_token=7,
        rls_tx_epoch=12,
        request_id="req-aaaa",
        issued_at_mono_ns=1_200,
        ttl_ns=100,
    )
    with pytest.raises(WitnessBindingError, match="overlapping"):
        combine_witnesses(w_short, w_late_only, now_mono_ns=1_200)


def test_assert_bound_latency_budget_flake_free() -> None:
    """Assert median assert_bound latency stays well below 50 us under tracing."""
    pid = uuid.uuid4()
    ws_id = uuid.uuid4()
    oid = uuid.uuid4()
    sess = _FakeSession({"rls_tx_epoch": next_rls_tx_epoch()})
    w = _make_edit_witness(
        principal_id=pid,
        workspace_id=ws_id,
        object_id=oid,
        rls_tx_epoch=sess.info["rls_tx_epoch"],  # type: ignore[arg-type]
        issued_at_mono_ns=time.monotonic_ns(),
        ttl_ns=MAX_WITNESS_TTL_NS,
    )
    for _ in range(200):
        w.assert_bound(
            principal_id=pid,
            workspace_id=ws_id,
            object_id=oid,
            required_mask=int(Capability.EDIT),
            expected_fencing_token=7,
            session=sess,
            request_id="req-12345678",
        )
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        batch_means_ns: list[float] = []
        for _ in range(50):
            t0 = time.perf_counter_ns()
            for _ in range(40):
                w.assert_bound(
                    principal_id=pid,
                    workspace_id=ws_id,
                    object_id=oid,
                    required_mask=int(Capability.EDIT),
                    expected_fencing_token=7,
                    session=sess,
                    request_id="req-12345678",
                )
            batch_means_ns.append((time.perf_counter_ns() - t0) / 40.0)
    finally:
        if was_enabled:
            gc.enable()
    median_us = statistics.median(batch_means_ns) / 1_000.0
    assert median_us < 50.0, f"Median assert_bound latency {median_us:.2f} us exceeded 50 us"


def test_problem_help_catalog_new_codes_and_guard_helpers() -> None:
    """Verify PROBLEM_HELP_CATALOG entries and internal guard formatting helpers."""
    att_href, att_sum = resolve_problem_help("DELEGATION_ATTENUATION_VIOLATION")
    rev_href, rev_sum = resolve_problem_help("DELEGATION_CHAIN_REVOKED")
    assert (att_href, att_sum) != DEFAULT_PROBLEM_HELP
    assert (rev_href, rev_sum) != DEFAULT_PROBLEM_HELP
    assert att_href.startswith("/docs/zero-trust-security-and-access-visibility#")
    assert rev_href.startswith("/docs/zero-trust-security-and-access-visibility#")

    assert "ADMIN" in _format_missing_capability_detail(Capability.ADMIN)
    assert "EDIT" in _format_missing_capability_detail(Capability.EDIT)
    assert "VIEW" in _format_missing_capability_detail(Capability.VIEW)

    tok = _REQUEST_ID_CTX.set("ctx-req-42")
    try:
        assert _resolve_witness_request_id(None) == "ctx-req-42"
        req_ctx = type("_ReqCtx", (), {"state": type("_St", (), {})()})()
        assert _resolve_witness_request_id(None, request=req_ctx) == "ctx-req-42"
        assert req_ctx.state.witness_request_id == "ctx-req-42"
    finally:
        _REQUEST_ID_CTX.reset(tok)
    tok_empty = _REQUEST_ID_CTX.set("")
    try:
        s = _FakeSession({})
        r1 = _resolve_witness_request_id(s)
        r2 = _resolve_witness_request_id(s)
        assert r1 == r2
        assert _resolve_witness_request_id(None) != r1
        req_st = type("_ReqSt", (), {"state": type("_St", (), {})()})()
        r_req1 = _resolve_witness_request_id(None, request=req_st)
        r_req2 = _resolve_witness_request_id(_FakeSession({}), request=req_st)
        assert r_req1 == r_req2
    finally:
        _REQUEST_ID_CTX.reset(tok_empty)


@pytest.mark.asyncio
async def test_rls_tx_epoch_lifecycle_savepoint_rebind_and_end(
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify rls_tx_epoch across commit, rollback, nested savepoint, and mid-tx rebind."""
    factory = RLSSessionFactory(pg_worker_db)
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()
    other_pid = uuid.uuid4()
    ctx = RLSContext(principal_id=pid, workspace_id=ws_id, token_scopes=("session",), aal_level=2)
    ctx_other = RLSContext(
        principal_id=other_pid, workspace_id=ws_id, token_scopes=("session",), aal_level=1
    )

    async with factory.session(ctx) as sess:
        epoch1 = sess.info.get("rls_tx_epoch")
        assert isinstance(epoch1, int)
        w1 = _make_edit_witness(
            principal_id=pid,
            workspace_id=ws_id,
            rls_tx_epoch=epoch1,
            issued_at_mono_ns=time.monotonic_ns(),
        )
        # Nested savepoint without rebind preserves outer epoch.
        async with sess.begin_nested():
            assert sess.info.get("rls_tx_epoch") == epoch1
            w1.assert_bound(principal_id=pid, session=sess)
        assert sess.info.get("rls_tx_epoch") == epoch1

        # Nested savepoint WITH rebind + rollback rotates epoch (defeats privilege splicing).
        async with sess.begin_nested() as sp:
            await bind_rls_context(sess, ctx_other)
            epoch_sp = sess.info.get("rls_tx_epoch")
            assert isinstance(epoch_sp, int)
            assert epoch_sp > epoch1
            w_sp = _make_edit_witness(
                principal_id=other_pid,
                workspace_id=ws_id,
                rls_tx_epoch=epoch_sp,
                issued_at_mono_ns=time.monotonic_ns(),
            )
            await sp.rollback()
        epoch_after_sp = sess.info.get("rls_tx_epoch")
        assert isinstance(epoch_after_sp, int)
        assert epoch_after_sp > epoch_sp
        assert sess.info.get("rls_context") == ctx
        with pytest.raises(WitnessBindingError):
            w_sp.assert_bound(principal_id=other_pid, session=sess)

        # Mid-tx explicit rebind rotates epoch.
        await bind_rls_context(sess, ctx_other)
        epoch2 = sess.info.get("rls_tx_epoch")
        assert isinstance(epoch2, int)
        assert epoch2 > epoch_after_sp
        with pytest.raises(WitnessBindingError):
            w1.assert_bound(principal_id=pid, session=sess)

        # Commit clears epoch; next query starts a fresh epoch.
        await sess.commit()
        assert sess.info.get("rls_tx_epoch") is None
        with pytest.raises(WitnessBindingError):
            w1.assert_bound(principal_id=pid, session=sess)
        await sess.scalar(text("SELECT 1"))
        epoch3 = sess.info.get("rls_tx_epoch")
        assert isinstance(epoch3, int)
        assert epoch3 > epoch2
    assert sess.info.get("rls_tx_epoch") is None

    # Direct connection bind_rls_context_sync stamps conn.info epoch too.
    async with pg_worker_db.begin() as conn:
        await conn.run_sync(bind_rls_context_sync, ctx)
        assert isinstance(conn.info.get("rls_tx_epoch"), int)

    # Unbound outer RLSAsyncSession: binding inside a SAVEPOINT then rolling back MUST
    # restore unbound state (pop rls_bound, rls_context, rls_tx_epoch) and block ORM queries.
    async with factory.sessionmaker() as raw_sess, raw_sess.begin():
        async with raw_sess.begin_nested() as sp_unbound:
            await bind_rls_context(raw_sess, ctx)
            assert raw_sess.info.get("rls_bound") is True
            assert isinstance(raw_sess.info.get("rls_tx_epoch"), int)
            await sp_unbound.rollback()
        assert raw_sess.info.get("rls_bound") is None
        assert raw_sess.info.get("rls_context") is None
        assert raw_sess.info.get("rls_tx_epoch") is None
        with pytest.raises(UnboundRLSSessionError):
            await raw_sess.execute(select(literal(1)))

    # Double-nested SAVEPOINT rollbacks preserve outer snapshot keyed by transaction id.
    ctx_third = RLSContext(
        principal_id=uuid.uuid4(), workspace_id=ws_id, token_scopes=("session",), aal_level=1
    )
    async with factory.session(ctx) as sess:
        base_epoch = sess.info["rls_tx_epoch"]
        async with sess.begin_nested() as sp1:
            await bind_rls_context(sess, ctx_other)
            ep1 = sess.info["rls_tx_epoch"]
            assert ep1 > base_epoch
            async with sess.begin_nested() as sp2:
                await bind_rls_context(sess, ctx_third)
                ep2 = sess.info["rls_tx_epoch"]
                assert ep2 > ep1
                await sp2.rollback()
            assert sess.info["rls_context"] == ctx_other
            ep_after_sp2 = sess.info["rls_tx_epoch"]
            assert ep_after_sp2 > ep2
            await sp1.rollback()
        assert sess.info["rls_context"] == ctx
        ep_after_sp1 = sess.info["rls_tx_epoch"]
        assert ep_after_sp1 > ep_after_sp2
        # Rolling back outer sp1 while inner sp2 is still open ends both before soft rollback.
        async with sess.begin_nested() as sp_outer:
            await bind_rls_context(sess, ctx_other)
            async with sess.begin_nested():
                await bind_rls_context(sess, ctx_third)
                ep_nested = sess.info["rls_tx_epoch"]
                await sp_outer.rollback()
        assert sess.info["rls_context"] == ctx
        assert sess.info["rls_tx_epoch"] > ep_nested


@pytest.mark.asyncio
async def test_fastapi_guards_s34_anti_enum_and_admin_audit(
    db_session: AsyncSession,
) -> None:
    """Verify Depends(require_capability_witness), require_admin_aal2_witness, and S3.4 404/403."""
    ws_a = await create_workspace(db_session, name="Guard A")
    ws_b = await create_workspace(db_session, name="Guard B")
    admin_a = await create_user(db_session, ws_a, handle="@gw_adm", display_name="GW Admin")
    viewer_a = await create_user(db_session, ws_a, handle="@gw_vwr", display_name="GW Viewer")
    denied_a = await create_user(db_session, ws_a, handle="@gw_den", display_name="GW Denied")
    proj_a1 = await create_project(db_session, ws_a, identifier="GWA1", created_by_id=admin_a)
    proj_a2 = await create_project(db_session, ws_a, identifier="GWA2", created_by_id=admin_a)
    proj_b1 = await create_project(db_session, ws_b, identifier="GWB1", created_by_id=admin_a)
    await add_role_binding(
        db_session, ws_a, admin_a, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_a, admin_a, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a1
    )
    await add_role_binding(
        db_session, ws_a, viewer_a, role="VIEWER", scope_type="project", project_id=proj_a1
    )
    await add_role_binding(
        db_session, ws_a, denied_a, role="MEMBER", scope_type="project", project_id=proj_a1
    )
    iss_a1 = await create_registered_object(
        db_session, ws_a, kind="issue", key="GWA1-1", project_id=proj_a1, created_by_id=admin_a
    )
    iss_a2 = await create_registered_object(
        db_session, ws_a, kind="issue", key="GWA2-1", project_id=proj_a2, created_by_id=admin_a
    )
    iss_b1 = await create_registered_object(
        db_session, ws_b, kind="issue", key="GWB1-1", project_id=proj_b1, created_by_id=admin_a
    )
    await add_acl_entry(
        db_session, ws_a, iss_a1, denied_a, effect="DENY", capability_mask=int(Capability.VIEW)
    )
    await rebuild_era(db_session, ws_a)
    await rebuild_era(db_session, ws_b)
    db_session.info["rls_tx_epoch"] = next_rls_tx_epoch()
    db_session.info["workspace_id"] = ws_a

    active_principal: dict[str, PrincipalContext] = {
        "p": PrincipalContext(
            principal_id=admin_a, workspace_id=ws_a, token_scopes=("session",), aal_level=2
        )
    }

    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]

    async def _override_principal() -> PrincipalContext:
        return active_principal["p"]

    async def _override_session() -> AsyncSession:
        return db_session

    app.dependency_overrides[get_principal] = _override_principal
    app.dependency_overrides[require_admin_aal2] = _override_principal
    app.dependency_overrides[get_rls_session] = _override_session

    @app.get("/items/{object_id}")
    async def _get_item(
        object_id: uuid.UUID,
        w: Annotated[
            LemmaWitness[EditProven],
            Depends(require_capability_witness(Capability.EDIT)),
        ],
    ) -> dict[str, Any]:
        w.assert_bound(
            principal_id=active_principal["p"].principal_id,
            workspace_id=ws_a,
            object_id=object_id,
            required_mask=int(Capability.EDIT),
            session=db_session,
        )
        return {"ok": True, "mask": w.capability_mask}

    @app.post("/items-body")
    async def _post_item_body(
        w: Annotated[
            LemmaWitness[EditProven],
            Depends(require_capability_witness(Capability.EDIT, body_attr="target_id")),
        ],
    ) -> dict[str, Any]:
        return {"ok": True, "oid": str(w.object_id)}

    @app.get("/api/v1/admin/probe")
    async def _admin_probe(
        w: Annotated[LemmaWitness[AdminAal2Proven], Depends(require_admin_aal2_witness)],
    ) -> dict[str, Any]:
        w.assert_bound(principal_id=active_principal["p"].principal_id, workspace_id=ws_a)
        return {"ok": True, "mask": w.capability_mask}

    @app.get("/api/v1/admin/probe-tx")
    async def _admin_probe_tx(
        w: Annotated[LemmaWitness[AdminAal2Proven], Depends(require_admin_aal2_tx_witness)],
    ) -> dict[str, Any]:
        w.assert_bound(
            principal_id=active_principal["p"].principal_id,
            workspace_id=ws_a,
            session=db_session,
        )
        return {"ok": True, "epoch": w.rls_tx_epoch}

    @app.get("/api/v1/admin/items/{object_id}")
    async def _admin_item_combined(
        object_id: uuid.UUID,
        w_admin: Annotated[LemmaWitness[AdminAal2Proven], Depends(require_admin_aal2_tx_witness)],
        w_edit: Annotated[
            LemmaWitness[EditProven],
            Depends(require_capability_witness(Capability.EDIT)),
        ],
    ) -> dict[str, Any]:
        w_edit.assert_bound(
            principal_id=active_principal["p"].principal_id,
            object_id=object_id,
            required_mask=int(Capability.EDIT),
            session=db_session,
        )
        conj = combine_witnesses(w_admin, w_edit)
        conj.assert_bound(
            principal_id=active_principal["p"].principal_id,
            workspace_id=w_edit.workspace_id,
            required_mask=int(Capability.EDIT),
            session=db_session,
        )
        return {
            "ok": True,
            "workspace_id": str(conj.workspace_id),
            "request_id": conj.request_id,
            "mask": conj.capability_mask,
        }

    assert assert_admin_routes_protected(app) == []

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Positive admin EDIT + admin AAL2 + tx witness.
        t0 = time.monotonic()
        r_ok = await client.get(f"/items/{iss_a1}")
        assert r_ok.status_code == 200
        assert (time.monotonic() - t0) * 1000.0 >= 24.0

        r_body = await client.post("/items-body", json={"target_id": str(iss_a1)})
        assert r_body.status_code == 200
        assert r_body.json()["oid"] == str(iss_a1)

        r_adm = await client.get("/api/v1/admin/probe")
        assert r_adm.status_code == 200
        assert r_adm.json()["mask"] == int(Capability.ALL)
        r_adm_tx = await client.get("/api/v1/admin/probe-tx")
        assert r_adm_tx.status_code == 200

        # Combined ambient admin + object EDIT witness succeeds without RequestIdMiddleware.
        r_comb = await client.get(f"/api/v1/admin/items/{iss_a1}")
        assert r_comb.status_code == 200
        assert r_comb.json()["workspace_id"] == str(ws_a)
        assert r_comb.json()["mask"] == int(Capability.ALL)

        # Cross-workspace scoping via request.state.scoped_workspace_id (no session_factory).
        fake_req_scoped = type(
            "_ScopedReq",
            (),
            {
                "app": type("_App", (), {"state": type("_AppSt", (), {})()})(),
                "state": type("_St", (), {"scoped_workspace_id": ws_b})(),
                "headers": {},
            },
        )()
        w_scoped_state = await require_admin_aal2_witness(
            fake_req_scoped,
            active_principal["p"],
        )
        assert w_scoped_state.workspace_id == ws_b

        # Cross-workspace scoping via app.state.session_factory + X-KB-Scope-Workspace header.
        class _SavepointSessionFactory:
            @asynccontextmanager
            async def session(self, _ctx: RLSContext) -> AsyncIterator[AsyncSession]:
                yield db_session

        await add_role_binding(db_session, ws_a, admin_a, role="SERVER_ADMIN", scope_type="server")
        await rebuild_era(db_session, ws_b)
        db_session.info["workspace_id"] = ws_b
        app.state.session_factory = _SavepointSessionFactory()
        try:
            r_comb_b = await client.get(
                f"/api/v1/admin/items/{iss_b1}",
                headers={"X-KB-Scope-Workspace": str(ws_b)},
            )
            assert r_comb_b.status_code == 200
            assert r_comb_b.json()["workspace_id"] == str(ws_b)
        finally:
            delattr(app.state, "session_factory")
            db_session.info["workspace_id"] = ws_a

        # CredentialBoundary clamps ambient admin witness capability mask.
        active_principal["p"] = PrincipalContext(
            principal_id=admin_a,
            workspace_id=ws_a,
            token_scopes=("session",),
            aal_level=2,
            credential_boundary=CredentialBoundary(
                scope_tier="workspace",
                surface="admin",
                workspace_allowlist=frozenset({ws_a}),
                project_allowlist=frozenset(),
                capability_mask=int(Capability.VIEW),
                allowed_tools=None,
                allowed_cidrs=(),
                has_aal2_provenance=True,
            ),
        )
        r_adm_clamped = await client.get("/api/v1/admin/probe")
        assert r_adm_clamped.status_code == 200
        assert r_adm_clamped.json()["mask"] == 1
        r_adm_tx_clamped = await client.get("/api/v1/admin/probe-tx")
        assert r_adm_tx_clamped.status_code == 200

        # 2. Missing VIEW, nonexistent UUID, cross-WS UUID, malformed UUID, bad JSON -> 404.
        active_principal["p"] = PrincipalContext(
            principal_id=denied_a, workspace_id=ws_a, token_scopes=("session",)
        )
        t_miss = time.monotonic()
        r_miss = await client.get(f"/items/{uuid.uuid4()}")
        assert r_miss.status_code == 404
        assert (time.monotonic() - t_miss) * 1000.0 >= 24.0
        r_den = await client.get(f"/items/{iss_a1}")
        assert r_den.status_code == 404
        assert r_den.json()["code"] == r_miss.json()["code"]
        assert (await client.get(f"/items/{iss_b1}")).status_code == 404
        assert (await client.get("/items/not-a-uuid")).status_code == 404
        assert (
            await client.post(
                "/items-body", content=b"{bad", headers={"content-type": "application/json"}
            )
        ).status_code == 404
        assert (await client.post("/items-body", json={})).status_code == 404

        # 3. Ephemeral project confinement returns 404 for out-of-project object.
        active_principal["p"] = PrincipalContext(
            principal_id=admin_a,
            workspace_id=ws_a,
            token_scopes=("session",),
            ephemeral_project_id=proj_a1,
        )
        assert (await client.get(f"/items/{iss_a2}")).status_code == 404

        # 4. VIEW held without EDIT returns 403 INSUFFICIENT_CAPABILITY.
        active_principal["p"] = PrincipalContext(
            principal_id=viewer_a, workspace_id=ws_a, token_scopes=("session",)
        )
        r_403 = await client.get(f"/items/{iss_a1}")
        assert r_403.status_code == 403
        assert r_403.json()["code"] == "INSUFFICIENT_CAPABILITY"

        # 5. Missing rls_tx_epoch fails closed with UnboundRLSSessionError.
        saved_epoch = db_session.info.pop("rls_tx_epoch")
        try:
            active_principal["p"] = PrincipalContext(
                principal_id=admin_a, workspace_id=ws_a, token_scopes=("session",), aal_level=2
            )
            with pytest.raises(UnboundRLSSessionError):
                await _admin_probe_tx(
                    await require_admin_aal2_tx_witness(None, active_principal["p"], db_session)  # type: ignore[arg-type]
                )
            with pytest.raises(UnboundRLSSessionError):
                await require_capability_witness(Capability.EDIT)(
                    type(
                        "_Req",
                        (),
                        {"path_params": {"object_id": str(iss_a1)}, "query_params": {}},
                    )(),
                    active_principal["p"],
                    db_session,
                )
        finally:
            db_session.info["rls_tx_epoch"] = saved_epoch

    # Direct query-param extraction helper check.
    q_req = type("_QReq", (), {"path_params": {}, "query_params": {"object_id": str(iss_a1)}})()
    assert (
        await _extract_target_object_id(q_req, object_param="object_id", body_attr=None) == iss_a1
    )
    with pytest.raises(ProblemException) as exc_nf:
        await _extract_target_object_id(
            type("_EReq", (), {"path_params": {}, "query_params": {}})(),
            object_param="object_id",
            body_attr=None,
        )
    assert exc_nf.value.status == 404
